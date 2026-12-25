"use client";

import * as React from "react";
import Link from "next/link";
import {
    BookPlus,
    Check,
    FilePlus2,
    Loader2,
    Sparkles,
    Trash2,
    X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
    applyBookFromResearch,
    createChapterDraftFromChat,
    getBookChapters,
    getBooks,
    getWritingStatus,
    importChatToBookSources,
    previewBookFromResearch,
    type BookRead,
    type BookType,
    type ChapterOutlineItem,
    type ResearchOutlineNode,
    type SourceUsageRole,
    type ZenKBCitationEntry,
} from "@/lib/api";

export interface SendChatToBookModalProps {
    open: boolean;
    searchSpaceId: number | null;
    messageId: string;
    content: string;
    citations?: Record<string, ZenKBCitationEntry>;
    onClose: () => void;
}

type ModalTab = "source" | "draft" | "outline";

function defaultTitleFromContent(content: string): string {
    const firstLine = (content || "")
        .split("\n")
        .map((line) => line.replace(/^#+\s*/, "").trim())
        .find(Boolean);
    return (firstLine || "研究结论").slice(0, 80);
}

function flattenChapters(
    nodes: ChapterOutlineItem[],
    depth = 0,
): Array<{ node: ChapterOutlineItem; depth: number }> {
    const out: Array<{ node: ChapterOutlineItem; depth: number }> = [];
    for (const node of nodes) {
        out.push({ node, depth });
        out.push(...flattenChapters(node.children ?? [], depth + 1));
    }
    return out;
}

export function SendChatToBookModal({
    open,
    searchSpaceId,
    messageId,
    content,
    citations,
    onClose,
}: SendChatToBookModalProps) {
    const [tab, setTab] = React.useState<ModalTab>("source");
    const [books, setBooks] = React.useState<BookRead[]>([]);
    const [bookId, setBookId] = React.useState<number | null>(null);
    const [chapters, setChapters] = React.useState<ChapterOutlineItem[]>([]);
    const [chapterId, setChapterId] = React.useState<string>("");
    const [aiEnabled, setAiEnabled] = React.useState(true);

    // Tab 1 & 2 fields
    const [title, setTitle] = React.useState("");
    const [body, setBody] = React.useState("");
    const [usageRole, setUsageRole] =
        React.useState<SourceUsageRole>("evidence");
    const [includeCitations, setIncludeCitations] = React.useState(true);

    // Tab 3 AI Outline fields
    const [bookType, setBookType] = React.useState<BookType>("nonfiction");
    const [applyMode, setApplyMode] = React.useState<"create_new" | "append">(
        "create_new",
    );
    const [previewTitle, setPreviewTitle] = React.useState("");
    const [previewDesc, setPreviewDesc] = React.useState("");
    const [previewChapters, setPreviewChapters] = React.useState<
        ResearchOutlineNode[]
    >([]);
    const [previewLoading, setPreviewLoading] = React.useState(false);

    const [submitting, setSubmitting] = React.useState(false);
    const [error, setError] = React.useState<string | null>(null);
    const [successInfo, setSuccessInfo] = React.useState<{
        message: string;
        bookId: number;
    } | null>(null);

    const citationCount = Object.keys(citations ?? {}).length;

    React.useEffect(() => {
        if (!open) return;
        setTab("source");
        setTitle(defaultTitleFromContent(content));
        setBody(content);
        setIncludeCitations(true);
        setPreviewChapters([]);
        setError(null);
        setSuccessInfo(null);
    }, [open, content, messageId]);

    React.useEffect(() => {
        if (!open || !searchSpaceId) return;
        let cancelled = false;
        void Promise.all([
            getBooks(searchSpaceId),
            getWritingStatus().catch(() => null),
        ])
            .then(([booksRes, status]) => {
                if (cancelled) return;
                setBooks(booksRes.items);
                setBookId((curr) => curr ?? booksRes.items[0]?.id ?? null);
                if (status) {
                    setAiEnabled(status.ai_enabled !== false);
                }
            })
            .catch((err: unknown) => {
                if (!cancelled) {
                    setError(
                        err instanceof Error ? err.message : "读取书目列表失败",
                    );
                }
            });
        return () => {
            cancelled = true;
        };
    }, [open, searchSpaceId]);

    React.useEffect(() => {
        if (!open || !bookId) {
            setChapters([]);
            return;
        }
        let cancelled = false;
        void getBookChapters(bookId)
            .then((res) => {
                if (!cancelled) setChapters(res);
            })
            .catch(() => {
                if (!cancelled) setChapters([]);
            });
        return () => {
            cancelled = true;
        };
    }, [open, bookId]);

    if (!open || !searchSpaceId) return null;

    const flatChapters = flattenChapters(chapters);

    const handleSaveSource = async () => {
        if (!bookId || !title.trim() || !body.trim()) return;
        setSubmitting(true);
        setError(null);
        try {
            const saved = await importChatToBookSources(bookId, {
                chapter_id: chapterId ? Number(chapterId) : null,
                title: title.trim(),
                content_md: body.trim(),
                usage_role: usageRole,
                include_citations: includeCitations,
                citations: citations ?? {},
                source_ref_id: `chat:${messageId}`,
            });
            setSuccessInfo({
                message: `已保存 ${saved.length} 条素材到书稿素材箱`,
                bookId,
            });
        } catch (err) {
            setError(err instanceof Error ? err.message : "保存素材失败");
        } finally {
            setSubmitting(false);
        }
    };

    const handleCreateDraft = async () => {
        if (!bookId || !title.trim() || !body.trim()) return;
        setSubmitting(true);
        setError(null);
        try {
            const res = await createChapterDraftFromChat(bookId, {
                title: title.trim(),
                content_md: body.trim(),
                parent_id: chapterId ? Number(chapterId) : null,
                citations: citations ?? {},
            });
            setSuccessInfo({
                message: `已创建新章节草稿「${res.chapter.title}」并自动防碰撞改写引用`,
                bookId,
            });
        } catch (err) {
            setError(err instanceof Error ? err.message : "生成章节草稿失败");
        } finally {
            setSubmitting(false);
        }
    };

    const handlePreviewOutline = async () => {
        setPreviewLoading(true);
        setError(null);
        try {
            const res = await previewBookFromResearch({
                search_space_id: searchSpaceId,
                research_text: body.trim() || content,
                citations: citations ?? {},
                target_book_id: applyMode === "append" ? bookId : null,
                book_type: bookType,
            });
            setPreviewTitle(res.title);
            setPreviewDesc(res.description);
            setPreviewChapters(res.chapters);
        } catch (err) {
            setError(err instanceof Error ? err.message : "AI 提炼预览失败");
        } finally {
            setPreviewLoading(false);
        }
    };

    const handleApplyOutline = async () => {
        if (previewChapters.length === 0) return;
        if (applyMode === "append" && !bookId) {
            setError("请选择要追加大纲的目标书稿");
            return;
        }
        setSubmitting(true);
        setError(null);
        try {
            const res = await applyBookFromResearch({
                search_space_id: searchSpaceId,
                mode: applyMode,
                target_book_id: applyMode === "append" ? bookId : null,
                title: previewTitle.trim() || title.trim() || "研究综合书稿",
                book_type: bookType,
                description: previewDesc,
                research_text: body.trim() || content,
                citations: citations ?? {},
                chapters: previewChapters,
            });
            setSuccessInfo({
                message:
                    res.mode === "append"
                        ? `已提交待审追加提案 #${res.proposal_id}，请前往书稿待审队列确认（目标书既有章节未改动）`
                        : `已创建新书并生成 ${res.created_chapter_ids.length} 个大纲章节`,
                bookId: res.book_id,
            });
        } catch (err) {
            setError(err instanceof Error ? err.message : "应用大纲失败");
        } finally {
            setSubmitting(false);
        }
    };

    return (
        <div
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-[1px]"
            role="dialog"
            aria-modal="true"
            aria-label="将研究结论转入书稿"
        >
            <div className="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-2xl border border-border/80 bg-card p-5 shadow-2xl">
                <div className="mb-3 flex items-center justify-between">
                    <div className="flex items-center gap-2">
                        <BookPlus className="h-4 w-4 text-primary" />
                        <h3 className="font-display text-base font-semibold text-foreground">
                            研究结论转入书稿
                        </h3>
                        {citationCount > 0 && (
                            <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-medium text-primary">
                                含 {citationCount} 条已验签引用
                            </span>
                        )}
                    </div>
                    <button
                        type="button"
                        onClick={onClose}
                        aria-label="关闭弹窗"
                        className="inline-flex h-7 w-7 items-center justify-center rounded-full text-muted-foreground hover:bg-muted"
                    >
                        <X className="h-4 w-4" />
                    </button>
                </div>

                <div className="mb-4 flex rounded-xl border border-border/70 bg-background/60 p-1 text-xs">
                    {(
                        [
                            { id: "source", label: "存为书稿素材", icon: BookPlus },
                            { id: "draft", label: "生成新章节草稿", icon: FilePlus2 },
                            { id: "outline", label: "AI 提炼大纲", icon: Sparkles },
                        ] as const
                    ).map((item) => {
                        const Icon = item.icon;
                        return (
                            <button
                                key={item.id}
                                type="button"
                                onClick={() => {
                                    setTab(item.id);
                                    setError(null);
                                    setSuccessInfo(null);
                                }}
                                className={cn(
                                    "flex flex-1 items-center justify-center gap-1.5 rounded-lg py-1.5 font-medium transition",
                                    tab === item.id
                                        ? "bg-primary text-primary-foreground shadow-sm"
                                        : "text-muted-foreground hover:text-foreground",
                                )}
                            >
                                <Icon className="h-3.5 w-3.5" />
                                {item.label}
                            </button>
                        );
                    })}
                </div>

                {error && (
                    <p className="mb-3 rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
                        {error}
                    </p>
                )}

                {successInfo && (
                    <div className="mb-3 flex items-center justify-between gap-2 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3 py-2.5 text-xs text-emerald-800 dark:text-emerald-200">
                        <span className="inline-flex items-center gap-1.5">
                            <Check className="h-4 w-4 shrink-0" />
                            {successInfo.message}
                        </span>
                        <Link
                            href={`/books/${successInfo.bookId}`}
                            className="shrink-0 font-semibold text-primary underline"
                        >
                            前往书稿 →
                        </Link>
                    </div>
                )}

                <div className="min-h-0 flex-1 space-y-3 overflow-y-auto pr-1 text-xs">
                    {(tab === "source" || tab === "draft") && (
                        <>
                            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                                <div>
                                    <label className="mb-1 block font-medium text-muted-foreground">
                                        目标书稿
                                    </label>
                                    <select
                                        value={bookId ?? ""}
                                        onChange={(e) =>
                                            setBookId(
                                                e.target.value
                                                    ? Number(e.target.value)
                                                    : null,
                                            )
                                        }
                                        className="w-full rounded-xl border border-border/70 bg-background px-2.5 py-1.5"
                                    >
                                        {books.length === 0 && (
                                            <option value="">
                                                当前空间暂无书稿
                                            </option>
                                        )}
                                        {books.map((b) => (
                                            <option key={b.id} value={b.id}>
                                                {b.title}
                                            </option>
                                        ))}
                                    </select>
                                </div>
                                <div>
                                    <label className="mb-1 block font-medium text-muted-foreground">
                                        {tab === "source"
                                            ? "绑定章节（可选）"
                                            : "挂接父节点（可选）"}
                                    </label>
                                    <select
                                        value={chapterId}
                                        onChange={(e) =>
                                            setChapterId(e.target.value)
                                        }
                                        className="w-full rounded-xl border border-border/70 bg-background px-2.5 py-1.5"
                                    >
                                        <option value="">
                                            {tab === "source"
                                                ? "全书公共素材"
                                                : "全书末尾（顶级章节）"}
                                        </option>
                                        {flatChapters.map(({ node, depth }) => (
                                            <option
                                                key={node.id}
                                                value={String(node.id)}
                                            >
                                                {"　".repeat(depth)}
                                                {node.title}
                                            </option>
                                        ))}
                                    </select>
                                </div>
                            </div>

                            <div>
                                <label className="mb-1 block font-medium text-muted-foreground">
                                    {tab === "source" ? "素材标题" : "新章节标题"}
                                </label>
                                <input
                                    type="text"
                                    value={title}
                                    onChange={(e) => setTitle(e.target.value)}
                                    className="w-full rounded-xl border border-border/70 bg-background px-3 py-1.5"
                                />
                            </div>

                            {tab === "source" && (
                                <div className="flex flex-wrap items-center gap-4">
                                    <select
                                        value={usageRole}
                                        onChange={(e) =>
                                            setUsageRole(
                                                e.target.value as SourceUsageRole,
                                            )
                                        }
                                        className="rounded-xl border border-border/70 bg-background px-2.5 py-1.5"
                                    >
                                        <option value="evidence">论据 / 证据</option>
                                        <option value="quote">直接引用</option>
                                        <option value="background">背景资料</option>
                                        <option value="counterpoint">反方观点</option>
                                    </select>
                                    <label className="inline-flex items-center gap-1.5 text-muted-foreground">
                                        <input
                                            type="checkbox"
                                            checked={includeCitations}
                                            onChange={(e) =>
                                                setIncludeCitations(
                                                    e.target.checked,
                                                )
                                            }
                                            className="accent-primary"
                                        />
                                        同时导入本轮已引用来源（{citationCount} 条）
                                    </label>
                                </div>
                            )}

                            <div>
                                <label className="mb-1 block font-medium text-muted-foreground">
                                    正文内容（可编辑）
                                </label>
                                <textarea
                                    rows={7}
                                    value={body}
                                    onChange={(e) => setBody(e.target.value)}
                                    className="w-full rounded-xl border border-border/70 bg-background px-3 py-2 font-mono text-xs"
                                />
                            </div>
                        </>
                    )}

                    {tab === "outline" && (
                        <>
                            <div className="flex flex-wrap items-center gap-4 rounded-xl border border-border/60 bg-background/60 p-3">
                                <label className="inline-flex items-center gap-1.5">
                                    <input
                                        type="radio"
                                        name="applyMode"
                                        checked={applyMode === "create_new"}
                                        onChange={() =>
                                            setApplyMode("create_new")
                                        }
                                    />
                                    创建新书
                                </label>
                                <label className="inline-flex items-center gap-1.5">
                                    <input
                                        type="radio"
                                        name="applyMode"
                                        checked={applyMode === "append"}
                                        onChange={() => setApplyMode("append")}
                                    />
                                    追加到已有书（提交待审提案）
                                </label>
                                {applyMode === "create_new" ? (
                                    <select
                                        value={bookType}
                                        onChange={(e) =>
                                            setBookType(
                                                e.target.value as BookType,
                                            )
                                        }
                                        className="ml-auto rounded-lg border border-border/70 bg-background px-2 py-1"
                                    >
                                        <option value="nonfiction">非虚构专著</option>
                                        <option value="technical">技术与工程书</option>
                                        <option value="academic">学术专著/教材</option>
                                        <option value="fiction">虚构/小说</option>
                                    </select>
                                ) : (
                                    <select
                                        value={bookId ?? ""}
                                        onChange={(e) =>
                                            setBookId(
                                                e.target.value
                                                    ? Number(e.target.value)
                                                    : null,
                                            )
                                        }
                                        className="ml-auto rounded-lg border border-border/70 bg-background px-2 py-1"
                                    >
                                        {books.map((b) => (
                                            <option key={b.id} value={b.id}>
                                                {b.title}
                                            </option>
                                        ))}
                                    </select>
                                )}
                            </div>

                            <div className="flex items-center justify-between">
                                <span className="text-muted-foreground">
                                    {aiEnabled
                                        ? "先生成结构化大纲预览并编辑确认，再落地。"
                                        : "写作 AI 开关已关闭，无法执行 AI 大纲提炼（可使用前两个免 AI 入口）。"}
                                </span>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    disabled={!aiEnabled || previewLoading}
                                    onClick={() => void handlePreviewOutline()}
                                >
                                    {previewLoading && (
                                        <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                                    )}
                                    生成大纲预览
                                </Button>
                            </div>

                            {previewChapters.length > 0 && (
                                <div className="space-y-2 rounded-xl border border-border/70 bg-background/50 p-3">
                                    <input
                                        type="text"
                                        value={previewTitle}
                                        onChange={(e) =>
                                            setPreviewTitle(e.target.value)
                                        }
                                        placeholder="书名 / 追加主题"
                                        className="w-full rounded-lg border border-border/70 bg-background px-2.5 py-1.5 font-semibold"
                                    />
                                    <div className="space-y-1.5">
                                        {previewChapters.map((ch, idx) => (
                                            <div
                                                key={`${ch.chapter_key}-${idx}`}
                                                style={{
                                                    paddingLeft: `${Math.max(0, ch.level - 1) * 16}px`,
                                                }}
                                                className="flex items-center gap-2"
                                            >
                                                <span className="shrink-0 rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                                                    {ch.node_kind}
                                                </span>
                                                <input
                                                    type="text"
                                                    value={ch.title}
                                                    onChange={(e) => {
                                                        const next = [
                                                            ...previewChapters,
                                                        ];
                                                        next[idx] = {
                                                            ...ch,
                                                            title: e.target
                                                                .value,
                                                        };
                                                        setPreviewChapters(
                                                            next,
                                                        );
                                                    }}
                                                    className="flex-1 rounded-lg border border-border/60 bg-background px-2 py-1"
                                                />
                                                <button
                                                    type="button"
                                                    aria-label={`移除 ${ch.title}`}
                                                    onClick={() =>
                                                        setPreviewChapters(
                                                            (prev) =>
                                                                prev.filter(
                                                                    (_, i) =>
                                                                        i !==
                                                                        idx,
                                                                ),
                                                        )
                                                    }
                                                    className="text-muted-foreground hover:text-destructive"
                                                >
                                                    <Trash2 className="h-3.5 w-3.5" />
                                                </button>
                                            </div>
                                        ))}
                                    </div>
                                </div>
                            )}
                        </>
                    )}
                </div>

                <div className="mt-4 flex justify-end gap-2 border-t border-border/60 pt-3">
                    <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={onClose}
                    >
                        关闭
                    </Button>
                    {tab === "source" && (
                        <Button
                            type="button"
                            size="sm"
                            disabled={submitting || !bookId || !title.trim()}
                            onClick={() => void handleSaveSource()}
                        >
                            {submitting && (
                                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                            )}
                            保存为素材
                        </Button>
                    )}
                    {tab === "draft" && (
                        <Button
                            type="button"
                            size="sm"
                            disabled={submitting || !bookId || !title.trim()}
                            onClick={() => void handleCreateDraft()}
                        >
                            {submitting && (
                                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                            )}
                            创建章节草稿
                        </Button>
                    )}
                    {tab === "outline" && (
                        <Button
                            type="button"
                            size="sm"
                            disabled={
                                submitting || previewChapters.length === 0
                            }
                            onClick={() => void handleApplyOutline()}
                        >
                            {submitting && (
                                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                            )}
                            {applyMode === "append"
                                ? "提交追加提案"
                                : "确认创建新书"}
                        </Button>
                    )}
                </div>
            </div>
        </div>
    );
}

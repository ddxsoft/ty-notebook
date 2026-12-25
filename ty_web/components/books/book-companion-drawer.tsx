"use client";

import * as React from "react";
import {
    ArrowLeftToLine,
    Copy,
    Loader2,
    Plus,
    Send,
    Sparkles,
    Square,
    X,
} from "lucide-react";
import { MarkdownViewer } from "@/components/markdown-viewer";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { createChatThread, getThreadHistory, getThreads } from "@/lib/api";
import type { ZenKBCitationEntry } from "@/lib/api";
import { createChapterSnapshot, getBookProposals } from "@/lib/api";
import {
    parseHistoryMessage,
    useTaiyiChat,
    type TaiyiChatMessage,
} from "@/lib/use-taiyi-chat";
import type { BookRead } from "@/lib/api/books";
import type {
    ChapterRead,
    ProposalApplyResponse,
} from "@/lib/api/books";
import { BookProposalsTab } from "./book-proposals-tab";
import { CitationAuditPanel } from "./citation-audit-panel";
import { ConsistencyReportPanel } from "./consistency-report-panel";
import { BookExportPanel } from "./book-export-panel";

export interface BookCompanionDrawerProps {
    book: BookRead;
    chapterId: number | null;
    chapterTitle?: string | null;
    aiEnabled: boolean;
    open: boolean;
    onClose: () => void;
    onInsertAtCursor: (text: string) => void;
    onAppendToChapter: (text: string) => void;
    onCitationClick: (
        citationId: string,
        entry?: ZenKBCitationEntry | null,
    ) => void;
    /** v0.4.0 M3: review tab wiring. */
    expectedVersion?: number | null;
    refreshToken?: number;
    requestedTab?: {
        tab: CompanionTab;
        reviewSection?: ReviewSection;
        token: number;
    } | null;
    onChapterUpdated?: (chapter: ChapterRead) => void;
    onReviewSettled?: () => void;
    onLocateIssue?: (chapterId: number, excerpt: string) => void;
    onJobCreated?: () => void;
    /** v0.4.0 M4: export tab wiring. */
    exportEnabled?: boolean;
    exportFormats?: string[];
    linkedReaderItemId?: number | null;
    onReaderItemLinked?: (readerItemId: number) => void;
}

type CompanionTab = "companion" | "review" | "export";
type ReviewSection = "proposals" | "consistency" | "citations";

const NONFICTION_PROMPTS = [
    "从知识库补一条论据",
    "按细纲起草下一节",
    "检查术语一致性",
    "去掉这段的 AI 味",
] as const;

const FICTION_PROMPTS = [
    "续写当前场景",
    "深化感官描写",
    "检查人设口吻",
    "去掉这段的 AI 味",
] as const;

const AI_DISABLED_HINT =
    "写作 AI 已关闭（WRITING_AI_ENABLED=FALSE）——手工写作、快照与真相库仍完全可用。";

function errorText(error: unknown, fallback: string): string {
    return error instanceof Error ? error.message : fallback;
}

export function BookCompanionDrawer({
    book,
    chapterId,
    chapterTitle,
    aiEnabled,
    open,
    onClose,
    onInsertAtCursor,
    onAppendToChapter,
    onCitationClick,
    expectedVersion,
    refreshToken = 0,
    requestedTab,
    onChapterUpdated,
    onReviewSettled,
    onLocateIssue,
    onJobCreated,
    exportEnabled = true,
    exportFormats = [],
    linkedReaderItemId = null,
    onReaderItemLinked,
}: BookCompanionDrawerProps) {
    const companionTitle = `伴写 · ${book.title}`;
    const {
        messages,
        setMessages,
        input,
        setInput,
        handleInputChange,
        isLoading,
        error: chatError,
        sendMessage,
        stop,
    } = useTaiyiChat();

    const [threadId, setThreadId] = React.useState<number | null>(null);
    const [loadingThread, setLoadingThread] = React.useState(false);
    const [threadError, setThreadError] = React.useState<string | null>(null);
    const [tab, setTab] = React.useState<CompanionTab>("companion");
    const [reviewSection, setReviewSection] =
        React.useState<ReviewSection>("proposals");
    const [pendingCount, setPendingCount] = React.useState(0);
    const [snapshotting, setSnapshotting] = React.useState(false);
    const [snapshotSaved, setSnapshotSaved] = React.useState(false);
    const bottomRef = React.useRef<HTMLDivElement | null>(null);
    const threadIdRef = React.useRef<number | null>(null);

    React.useEffect(() => {
        if (!requestedTab) {
            return;
        }
        setTab(requestedTab.tab);
        if (requestedTab.reviewSection) {
            setReviewSection(requestedTab.reviewSection);
        }
    }, [requestedTab]);

    React.useEffect(() => {
        threadIdRef.current = threadId;
    }, [threadId]);

    React.useEffect(() => {
        if (!open) {
            stop();
        }
    }, [open, stop]);

    React.useEffect(() => {
        bottomRef.current?.scrollIntoView?.({ block: "end" });
    }, [messages, open]);

    React.useEffect(() => {
        if (!open) {
            return;
        }
        let cancelled = false;
        getBookProposals(book.id, { status: "pending" })
            .then((result) => {
                if (!cancelled) {
                    setPendingCount(result.pending_count);
                }
            })
            .catch(() => {
                if (!cancelled) {
                    setPendingCount(0);
                }
            });
        return () => {
            cancelled = true;
        };
    }, [book.id, open, refreshToken]);

    const handleApplied = React.useCallback(
        (result: ProposalApplyResponse) => {
            setPendingCount((count) => Math.max(0, count - 1));
            if (result.chapter) {
                onChapterUpdated?.(result.chapter);
            }
            onReviewSettled?.();
        },
        [onChapterUpdated, onReviewSettled],
    );

    const handleRejected = React.useCallback(
        () => {
            setPendingCount((count) => Math.max(0, count - 1));
            onReviewSettled?.();
        },
        [onReviewSettled],
    );

    React.useEffect(() => {
        if (!open || !aiEnabled) {
            return;
        }
        let cancelled = false;
        setLoadingThread(true);
        setThreadError(null);
        const load = async () => {
            try {
                const result = await getThreads(book.search_space_id);
                const companions = [
                    ...result.threads,
                    ...result.archived_threads,
                ].filter((thread) => thread.title === companionTitle);
                if (cancelled || companions.length === 0) {
                    return;
                }
                const first = companions[0];
                const history = await getThreadHistory(first.id);
                if (cancelled) {
                    return;
                }
                setThreadId(first.id);
                threadIdRef.current = first.id;
                setMessages(history.messages.map(parseHistoryMessage));
            } catch (error: unknown) {
                if (!cancelled) {
                    setThreadError(errorText(error, "加载伴写对话失败。"));
                }
            } finally {
                if (!cancelled) {
                    setLoadingThread(false);
                }
            }
        };
        void load();
        return () => {
            cancelled = true;
        };
    }, [aiEnabled, book.search_space_id, companionTitle, open, setMessages]);

    const ensureThread = React.useCallback(async (): Promise<number | null> => {
        const existing = threadIdRef.current;
        if (existing !== null) {
            return existing;
        }
        try {
            const created = await createChatThread(
                book.search_space_id,
                companionTitle,
            );
            setThreadId(created.id);
            threadIdRef.current = created.id;
            return created.id;
        } catch (error: unknown) {
            setThreadError(errorText(error, "新建伴写对话失败。"));
            return null;
        }
    }, [book.search_space_id, companionTitle]);

    const submit = React.useCallback(
        async (text: string) => {
            const query = text.trim();
            if (!query || isLoading || !aiEnabled) {
                return;
            }
            const target = await ensureThread();
            if (target === null) {
                return;
            }
            setInput("");
            void sendMessage({
                query,
                searchSpaceId: book.search_space_id,
                chatId: target,
                bookId: book.id,
                chapterId: chapterId ?? undefined,
            });
        },
        [
            aiEnabled,
            book.id,
            book.search_space_id,
            chapterId,
            ensureThread,
            isLoading,
            sendMessage,
            setInput,
        ],
    );

    const quickPrompts =
        book.book_type === "fiction" ? FICTION_PROMPTS : NONFICTION_PROMPTS;

    const createQuickSnapshot = React.useCallback(async () => {
        if (chapterId == null || snapshotting) {
            return;
        }
        setSnapshotting(true);
        setThreadError(null);
        try {
            await createChapterSnapshot(book.id, chapterId, "导出前快捷快照");
            setSnapshotSaved(true);
            window.setTimeout(() => setSnapshotSaved(false), 2500);
        } catch (error: unknown) {
            setThreadError(errorText(error, "创建快照失败。"));
        } finally {
            setSnapshotting(false);
        }
    }, [book.id, chapterId, snapshotting]);

    if (!open) {
        return null;
    }

    const renderMessage = (message: TaiyiChatMessage) => {
        const isUser = message.role === "user";
        return (
            <div
                key={message.id}
                className={cn("flex", isUser ? "justify-end" : "justify-start")}
            >
                <div
                    className={cn(
                        "max-w-[92%] rounded-2xl px-3 py-2 text-[13px] leading-6",
                        isUser
                            ? "rounded-br-md bg-primary text-primary-foreground"
                            : "rounded-bl-md border border-border/70 bg-background/85 text-foreground",
                    )}
                >
                    {isUser ? (
                        <p className="whitespace-pre-wrap break-words">
                            {message.content}
                        </p>
                    ) : message.content ? (
                        <MarkdownViewer
                            content={message.content}
                            citations={message.citations}
                            onCitationClick={(id) =>
                                onCitationClick(
                                    id,
                                    message.citations?.[id] ?? null,
                                )
                            }
                            className="text-[13px]"
                        />
                    ) : (
                        <span className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground">
                            <Loader2 className="h-3 w-3 animate-spin text-primary" />
                            正在思考…
                        </span>
                    )}
                    {!isUser && message.content ? (
                        <div className="mt-1 flex flex-wrap gap-1">
                            <button
                                type="button"
                                className="inline-flex items-center gap-1 rounded-full border border-border/60 px-1.5 py-0.5 text-[10px] text-muted-foreground transition hover:text-primary"
                                onClick={() => onInsertAtCursor(message.content)}
                            >
                                <ArrowLeftToLine className="h-2.5 w-2.5" />
                                插入到光标处
                            </button>
                            <button
                                type="button"
                                className="inline-flex items-center gap-1 rounded-full border border-border/60 px-1.5 py-0.5 text-[10px] text-muted-foreground transition hover:text-primary"
                                onClick={() => onAppendToChapter(message.content)}
                            >
                                <Plus className="h-2.5 w-2.5" />
                                追加到章末
                            </button>
                            <button
                                type="button"
                                className="inline-flex items-center gap-1 rounded-full border border-border/60 px-1.5 py-0.5 text-[10px] text-muted-foreground transition hover:text-primary"
                                onClick={() => {
                                    void navigator.clipboard?.writeText(
                                        message.content,
                                    );
                                }}
                            >
                                <Copy className="h-2.5 w-2.5" />
                                复制
                            </button>
                        </div>
                    ) : null}
                </div>
            </div>
        );
    };

    return (
        <aside
            aria-label="AI 伴写"
            data-testid="book-companion-drawer"
            className="fixed inset-x-0 bottom-0 z-40 flex h-[70vh] flex-col rounded-t-3xl border border-border/70 bg-card/95 shadow-2xl backdrop-blur xl:static xl:h-auto xl:w-[360px] xl:shrink-0 xl:rounded-2xl"
        >
            <div className="flex items-center justify-between gap-2 border-b border-border/60 px-3 py-2">
                <div className="min-w-0">
                    <p className="flex items-center gap-1 text-xs font-semibold text-foreground">
                        <Sparkles className="h-3.5 w-3.5 text-primary" />
                        AI 伴写
                    </p>
                    <p className="truncate text-[10px] text-muted-foreground">
                        {chapterTitle ? `当前章 · ${chapterTitle}` : "未选择章节"}
                    </p>
                </div>
                <div className="flex items-center gap-1">
                    <button
                        type="button"
                        aria-label="新建伴写对话"
                        disabled={!aiEnabled || isLoading}
                        onClick={() => {
                            stop();
                            setMessages([]);
                            setThreadId(null);
                            threadIdRef.current = null;
                        }}
                        className="rounded-full p-1 text-muted-foreground transition hover:text-primary disabled:opacity-40"
                    >
                        <Plus className="h-3.5 w-3.5" />
                    </button>
                    <button
                        type="button"
                        aria-label="关闭 AI 伴写"
                        onClick={onClose}
                        className="rounded-full p-1 text-muted-foreground transition hover:text-foreground"
                    >
                        <X className="h-3.5 w-3.5" />
                    </button>
                </div>
            </div>

            <div
                role="tablist"
                aria-label="伴写面板"
                className="flex items-center gap-1 border-b border-border/60 px-2 py-1"
            >
                <button
                    type="button"
                    role="tab"
                    aria-selected={tab === "companion"}
                    onClick={() => setTab("companion")}
                    className={cn(
                        "rounded-full px-2.5 py-0.5 text-[11px] transition",
                        tab === "companion"
                            ? "bg-primary/10 font-semibold text-primary"
                            : "text-muted-foreground",
                    )}
                >
                    AI 伴写
                </button>
                <button
                    type="button"
                    role="tab"
                    aria-selected={tab === "review"}
                    onClick={() => setTab("review")}
                    className={cn(
                        "inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] transition",
                        tab === "review"
                            ? "bg-primary/10 font-semibold text-primary"
                            : "text-muted-foreground",
                    )}
                >
                    审校与提案
                    {pendingCount > 0 ? (
                        <span className="rounded-full bg-destructive px-1.5 py-0.5 text-[9px] font-bold text-destructive-foreground">
                            {pendingCount}
                        </span>
                    ) : null}
                </button>
                <button
                    type="button"
                    role="tab"
                    aria-selected={tab === "export"}
                    onClick={() => setTab("export")}
                    className={cn(
                        "rounded-full px-2.5 py-0.5 text-[11px] transition",
                        tab === "export"
                            ? "bg-primary/10 font-semibold text-primary"
                            : "text-muted-foreground",
                    )}
                >
                    版本与导出
                </button>
            </div>

            {tab === "export" ? (
                <div className="flex min-h-0 flex-1 flex-col">
                    <div className="flex items-center justify-between gap-1 border-b border-border/50 px-3 py-1.5">
                        <span className="text-[10px] text-muted-foreground">
                            当前章：{chapterTitle ?? "未选择章节"}
                        </span>
                        <button
                            type="button"
                            aria-label="快捷快照"
                            disabled={chapterId == null || snapshotting}
                            onClick={() => void createQuickSnapshot()}
                            className="rounded-full border border-border/60 px-2 py-0.5 text-[10px] text-muted-foreground transition hover:text-primary disabled:opacity-40"
                        >
                            {snapshotSaved ? "已快照" : "快捷快照"}
                        </button>
                    </div>
                    <BookExportPanel
                        bookId={book.id}
                        bookType={book.book_type}
                        coverConfig={book.cover_config}
                        exportEnabled={exportEnabled}
                        exportFormats={exportFormats}
                        linkedReaderItemId={linkedReaderItemId}
                        refreshToken={refreshToken}
                        onReaderItemLinked={onReaderItemLinked}
                        onJobCreated={onJobCreated}
                        onError={setThreadError}
                    />
                </div>
            ) : tab === "review" ? (
                <div className="flex min-h-0 flex-1 flex-col">
                    <div className="flex items-center gap-1 border-b border-border/50 px-3 py-1.5">
                        <button
                            type="button"
                            aria-pressed={reviewSection === "proposals"}
                            onClick={() => setReviewSection("proposals")}
                            className={cn(
                                "rounded-full px-2.5 py-0.5 text-[10px] transition",
                                reviewSection === "proposals"
                                    ? "bg-primary/10 font-semibold text-primary"
                                    : "text-muted-foreground hover:text-foreground",
                            )}
                        >
                            待审提案
                        </button>
                        <button
                            type="button"
                            aria-pressed={reviewSection === "consistency"}
                            onClick={() => setReviewSection("consistency")}
                            className={cn(
                                "rounded-full px-2.5 py-0.5 text-[10px] transition",
                                reviewSection === "consistency"
                                    ? "bg-primary/10 font-semibold text-primary"
                                    : "text-muted-foreground hover:text-foreground",
                            )}
                        >
                            一致性体检
                        </button>
                        <button
                            type="button"
                            aria-pressed={reviewSection === "citations"}
                            onClick={() => setReviewSection("citations")}
                            className={cn(
                                "rounded-full px-2.5 py-0.5 text-[10px] transition",
                                reviewSection === "citations"
                                    ? "bg-primary/10 font-semibold text-primary"
                                    : "text-muted-foreground hover:text-foreground",
                            )}
                        >
                            引用体检
                        </button>
                    </div>
                    {reviewSection === "proposals" ? (
                        <BookProposalsTab
                            bookId={book.id}
                            chapterId={chapterId}
                            expectedVersion={expectedVersion}
                            aiEnabled={aiEnabled}
                            refreshToken={refreshToken}
                            onApplied={handleApplied}
                            onRejected={handleRejected}
                            onPendingCountChange={setPendingCount}
                            onError={setThreadError}
                        />
                    ) : reviewSection === "citations" ? (
                        <div className="min-h-0 flex-1 overflow-y-auto p-3">
                            <CitationAuditPanel
                                bookId={book.id}
                                chapterId={chapterId}
                                refreshToken={refreshToken}
                                onJumpToChapterLine={(chId) =>
                                    onLocateIssue?.(chId, "")
                                }
                                onInsertCitationKey={(key) =>
                                    onInsertAtCursor(`[citation:${key}]`)
                                }
                            />
                        </div>
                    ) : (
                        <ConsistencyReportPanel
                            bookId={book.id}
                            chapterId={chapterId}
                            aiEnabled={aiEnabled}
                            refreshToken={refreshToken}
                            onLocateIssue={onLocateIssue ?? (() => {})}
                            onJobCreated={onJobCreated}
                            onError={setThreadError}
                        />
                    )}
                </div>
            ) : !aiEnabled ? (
                <div className="space-y-2 p-3">
                    <p
                        role="status"
                        className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-[11px] leading-5 text-amber-800 dark:text-amber-200"
                    >
                        {AI_DISABLED_HINT}
                    </p>
                </div>
            ) : (
                <>
                    <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3">
                        {threadError ? (
                            <p role="alert" className="text-[11px] text-destructive">
                                {threadError}
                            </p>
                        ) : null}
                        {loadingThread ? (
                            <p className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                                <Loader2 className="h-3 w-3 animate-spin" />
                                正在加载伴写记录…
                            </p>
                        ) : messages.length === 0 ? (
                            <div className="space-y-1.5">
                                <p className="text-[11px] leading-5 text-muted-foreground">
                                    伴写会带上当前书的文风、术语与本章上下文，修改建议走待审提案。
                                </p>
                                <div className="flex flex-wrap gap-1">
                                    {quickPrompts.map((prompt) => (
                                        <button
                                            key={prompt}
                                            type="button"
                                            onClick={() => void submit(prompt)}
                                            className="rounded-full border border-border/60 bg-background/70 px-2 py-0.5 text-[10px] text-muted-foreground transition hover:border-primary/30 hover:text-primary"
                                        >
                                            {prompt}
                                        </button>
                                    ))}
                                </div>
                            </div>
                        ) : (
                            messages.map(renderMessage)
                        )}
                        {chatError ? (
                            <p role="alert" className="text-[11px] text-destructive">
                                {chatError}
                            </p>
                        ) : null}
                        <div ref={bottomRef} />
                    </div>

                    <form
                        className="flex items-end gap-1.5 border-t border-border/60 p-2"
                        onSubmit={(event) => {
                            event.preventDefault();
                            void submit(input);
                        }}
                    >
                        <textarea
                            aria-label="伴写输入"
                            value={input}
                            onChange={handleInputChange}
                            rows={2}
                            placeholder="问伴写：本节还缺哪类证据？"
                            className="min-h-[2.5rem] min-w-0 flex-1 resize-none rounded-xl border border-border/70 bg-background/70 px-2.5 py-1.5 text-[12px] outline-none focus:border-primary/40"
                        />
                        {isLoading ? (
                            <Button
                                type="button"
                                size="icon"
                                variant="outline"
                                aria-label="停止伴写"
                                className="h-8 w-8 shrink-0 rounded-full"
                                onClick={stop}
                            >
                                <Square className="h-3 w-3" />
                            </Button>
                        ) : (
                            <Button
                                type="submit"
                                size="icon"
                                aria-label="发送伴写消息"
                                className="h-8 w-8 shrink-0 rounded-full"
                            >
                                <Send className="h-3.5 w-3.5" />
                            </Button>
                        )}
                    </form>
                </>
            )}
        </aside>
    );
}

export function isZenKBCitation(citationId: string): boolean {
    return /^zk-\d+$/.test(citationId);
}

export type { ZenKBCitationEntry };

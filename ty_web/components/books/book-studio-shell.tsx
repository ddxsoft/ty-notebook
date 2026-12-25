"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { AlertTriangle, Loader2, Plus, X } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import {
    ChapterVersionConflictError,
    createBookJob,
    createBookChapter,
    createChapterSnapshot,
    deleteBookChapter,
    getBook,
    getBookChapter,
    getBookChapters,
    getBookSources,
    getWritingStatus,
    reorderBookChapters,
    updateBook,
    updateBookChapter,
    type BeatItem,
    type BookRead,
    type BookSourceDraftInput,
    type BookSourceRead,
    type ChapterNodeKind,
    type ChapterOutlineItem,
    type ChapterRead,
    type ChapterReorderItem,
    type ChapterStatus,
    type ChapterUpdatePayload,
    type ZenKBCitationEntry,
} from "@/lib/api";
import { CitationDrawer } from "@/components/citation-drawer";
import { BookToolbar, type EditorViewMode, type SaveState } from "./book-toolbar";
import { BookBinderSidebar } from "./book-binder-sidebar";
import {
    ChapterEditorPane,
    estimateChapterWords,
} from "./chapter-editor-pane";
import { InlineAiDiffBar } from "./inline-ai-diff-bar";
import { BookCompanionDrawer } from "./book-companion-drawer";
import { StyleGuideModal } from "./style-guide-modal";
import { SnapshotDiffModal } from "./snapshot-diff-modal";
import { SendToBookModal } from "./send-to-book-modal";
import { BookJobsBadge } from "./book-jobs-badge";
import { bookStatusMeta } from "./book-meta";

interface BookStudioShellProps {
    bookId: number;
}

interface ChapterDraft {
    title: string;
    content: string;
    outlineBrief: string;
    status: string;
    targetWordCount: number | null;
    beats: BeatItem[];
}

const WRITABLE_KINDS = new Set(["frontmatter", "chapter", "section", "appendix"]);

const EMPTY_SEND_TO_BOOK: BookSourceDraftInput = {
    source_type: "manual_snippet",
    title: "",
    excerpt: "",
};

function fromChapter(chapter: ChapterRead): ChapterDraft {
    return {
        title: chapter.title ?? "",
        content: chapter.content_md ?? "",
        outlineBrief: chapter.outline_brief ?? "",
        status: chapter.status ?? "idea",
        targetWordCount: chapter.target_word_count ?? null,
        beats: chapter.beat_sheet ?? [],
    };
}

function firstWritableId(nodes: ChapterOutlineItem[]): number | null {
    for (const node of nodes) {
        if (WRITABLE_KINDS.has(node.node_kind)) {
            return node.id;
        }
        const nested = firstWritableId(node.children ?? []);
        if (nested != null) {
            return nested;
        }
    }
    return null;
}

function updateOutlineChapterMeta(
    nodes: ChapterOutlineItem[],
    chapterId: number,
    patch: Partial<Pick<ChapterOutlineItem, "title" | "status" | "word_count" | "version">>,
): ChapterOutlineItem[] {
    return nodes.map((node) => {
        const updatedChildren =
            (node.children ?? []).length > 0
                ? updateOutlineChapterMeta(
                      node.children ?? [],
                      chapterId,
                      patch,
                  )
                : node.children;
        if (node.id === chapterId) {
            return { ...node, ...patch, children: updatedChildren };
        }
        return updatedChildren === node.children
            ? node
            : { ...node, children: updatedChildren };
    });
}

function chapterKeyOf(
    nodes: ChapterOutlineItem[],
    chapterId: number,
): string | null {
    for (const node of nodes) {
        if (node.id === chapterId) {
            return node.chapter_key;
        }
        const nested = chapterKeyOf(node.children ?? [], chapterId);
        if (nested) {
            return nested;
        }
    }
    return null;
}

export function BookStudioShell({ bookId }: BookStudioShellProps) {
    const router = useRouter();

    const [book, setBook] = React.useState<BookRead | null>(null);
    const [outline, setOutline] = React.useState<ChapterOutlineItem[]>([]);
    const [activeChapterId, setActiveChapterId] = React.useState<number | null>(
        null,
    );
    const [chapter, setChapter] = React.useState<ChapterRead | null>(null);
    const [draft, setDraft] = React.useState<ChapterDraft | null>(null);
    const [sources, setSources] = React.useState<BookSourceRead[]>([]);
    const [sendToBook, setSendToBook] =
        React.useState<BookSourceDraftInput | null>(null);
    const [reviewRefresh, setReviewRefresh] = React.useState(0);
    const [sourcesRefresh, setSourcesRefresh] = React.useState(0);
    const [companionRequest, setCompanionRequest] = React.useState<{
        tab: "companion" | "review" | "export";
        reviewSection?: "proposals" | "consistency";
        token: number;
    } | null>(null);
    const [locateRequest, setLocateRequest] = React.useState<{
        text: string;
        token: number;
    } | null>(null);

    const [loading, setLoading] = React.useState(true);
    const [chapterLoading, setChapterLoading] = React.useState(false);
    const [loadError, setLoadError] = React.useState<string | null>(null);
    const [actionError, setActionError] = React.useState<string | null>(null);

    const [dirty, setDirty] = React.useState(false);
    const [saving, setSaving] = React.useState(false);
    const [saveState, setSaveState] = React.useState<SaveState>("idle");
    const [conflict, setConflict] = React.useState<{
        currentVersion: number;
        message: string;
    } | null>(null);
    const [reloadToken, setReloadToken] = React.useState(0);

    const [viewMode, setViewMode] = React.useState<EditorViewMode>("edit");
    const [zenMode, setZenMode] = React.useState(false);
    const [binderCollapsed, setBinderCollapsed] = React.useState(false);
    const [beatsExpanded, setBeatsExpanded] = React.useState(false);
    const [binderBusy, setBinderBusy] = React.useState(false);
    const [snapshotting, setSnapshotting] = React.useState(false);
    const [snapshotSaved, setSnapshotSaved] = React.useState(false);
    const [snapshotOpen, setSnapshotOpen] = React.useState(false);
    const [pendingDelete, setPendingDelete] =
        React.useState<ChapterOutlineItem | null>(null);
    const [bookMetaOpen, setBookMetaOpen] = React.useState(false);
    const [bookMetaSaving, setBookMetaSaving] = React.useState(false);
    const [bookMetaError, setBookMetaError] = React.useState<string | null>(
        null,
    );
    const [bookMetaForm, setBookMetaForm] = React.useState({
        title: "",
        subtitle: "",
        author: "",
        targetWordCount: "",
        status: "planning",
    });
    const [aiEnabled, setAiEnabled] = React.useState(true);
    const [exportEnabled, setExportEnabled] = React.useState(true);
    const [exportFormats, setExportFormats] = React.useState<string[]>([]);
    const [styleGuideOpen, setStyleGuideOpen] = React.useState(false);
    const [companionOpen, setCompanionOpen] = React.useState(false);
    const [citationId, setCitationId] = React.useState<string | null>(null);
    const [citationEntry, setCitationEntry] =
        React.useState<ZenKBCitationEntry | null>(null);
    const [selection, setSelection] = React.useState<{
        start: number;
        end: number;
        text: string;
    } | null>(null);
    const [caretRequest, setCaretRequest] = React.useState<{
        text: string;
        token: number;
    } | null>(null);

    const savingRef = React.useRef(false);
    const draftRevisionRef = React.useRef(0);
    const snapshotSavedTimerRef = React.useRef<ReturnType<
        typeof setTimeout
    > | null>(null);

    React.useEffect(() => {
        return () => {
            if (snapshotSavedTimerRef.current) {
                clearTimeout(snapshotSavedTimerRef.current);
            }
        };
    }, []);

    React.useEffect(() => {
        let cancelled = false;
        setLoading(true);
        setLoadError(null);
        Promise.all([
            getBook(bookId),
            getBookChapters(bookId),
            Promise.resolve()
                .then(() => getWritingStatus())
                .catch(() => null),
        ])
            .then(([loadedBook, tree, status]) => {
                if (cancelled) {
                    return;
                }
                setAiEnabled(status ? status.ai_enabled : true);
                setExportEnabled(status ? status.export_enabled : true);
                setExportFormats(
                    status
                        ? (status.export_formats ?? [])
                        : ["markdown_zip", "epub"],
                );
                setBook(loadedBook);
                setOutline(tree);
                setBookMetaForm({
                    title: loadedBook.title ?? "",
                    subtitle: loadedBook.subtitle ?? "",
                    author: loadedBook.author ?? "",
                    targetWordCount: String(loadedBook.target_word_count ?? 0),
                    status: loadedBook.status ?? "planning",
                });
                setActiveChapterId((current) => current ?? firstWritableId(tree));
            })
            .catch((error: unknown) => {
                if (!cancelled) {
                    setLoadError(
                        error instanceof Error
                            ? error.message
                            : "无法加载书稿",
                    );
                }
            })
            .finally(() => {
                if (!cancelled) {
                    setLoading(false);
                }
            });
        return () => {
            cancelled = true;
        };
    }, [bookId]);

    React.useEffect(() => {
        if (activeChapterId == null) {
            return;
        }
        let cancelled = false;
        setChapterLoading(true);
        void getBookChapter(bookId, activeChapterId)
            .then((loaded) => {
                if (cancelled) {
                    return;
                }
                setChapter(loaded);
                setDraft(fromChapter(loaded));
                setDirty(false);
                setSaveState("saved");
            })
            .catch((error: unknown) => {
                if (!cancelled) {
                    setLoadError(
                        error instanceof Error
                            ? error.message
                            : "无法加载章节",
                    );
                }
            })
            .finally(() => {
                if (!cancelled) {
                    setChapterLoading(false);
                }
            });
        return () => {
            cancelled = true;
        };
    }, [bookId, activeChapterId, reloadToken]);

    React.useEffect(() => {
        if (activeChapterId == null) {
            setSources([]);
            return;
        }
        let cancelled = false;
        void getBookSources(bookId, {
            chapterId: activeChapterId,
            includeBookWide: true,
        })
            .then((items) => {
                if (!cancelled) {
                    setSources(items);
                }
            })
            .catch(() => {
                if (!cancelled) {
                    setSources([]);
                }
            });
        return () => {
            cancelled = true;
        };
    }, [bookId, activeChapterId]);

    const saveNow = React.useCallback(async (): Promise<boolean> => {
        if (!chapter || !draft) {
            return true;
        }
        if (savingRef.current) {
            return false;
        }
        savingRef.current = true;
        const sentRevision = draftRevisionRef.current;
        setSaving(true);
        setSaveState("saving");
        setActionError(null);

        const payload: ChapterUpdatePayload = {
            expected_version: chapter.version,
            title: draft.title.trim() || chapter.title,
            content_md: draft.content,
            outline_brief: draft.outlineBrief,
            status: draft.status as ChapterStatus,
            beat_sheet: draft.beats,
            citations_json: chapter.citations_json ?? {},
            target_word_count:
                draft.targetWordCount != null && draft.targetWordCount > 0
                    ? draft.targetWordCount
                    : null,
        };

        try {
            const updated = await updateBookChapter(
                bookId,
                chapter.id,
                payload,
            );
            setChapter(updated);
            if (draftRevisionRef.current === sentRevision) {
                setDraft(fromChapter(updated));
                setDirty(false);
                setSaveState("saved");
            } else {
                setDirty(true);
                setSaveState("dirty");
            }
            setOutline((current) =>
                updateOutlineChapterMeta(current, updated.id, {
                    title: updated.title,
                    status: updated.status,
                    word_count: updated.word_count,
                    version: updated.version,
                }),
            );
            setBook((current) =>
                current
                    ? {
                          ...current,
                          total_word_count: Math.max(
                              0,
                              current.total_word_count -
                                  chapter.word_count +
                                  updated.word_count,
                          ),
                      }
                    : current,
            );
            return true;
        } catch (error) {
            if (error instanceof ChapterVersionConflictError) {
                setConflict({
                    currentVersion: error.currentVersion,
                    message: error.message,
                });
                setSaveState("conflict");
            } else {
                setSaveState("error");
                setActionError(
                    error instanceof Error ? error.message : "保存章节失败",
                );
            }
            return false;
        } finally {
            savingRef.current = false;
            setSaving(false);
        }
    }, [bookId, chapter, draft]);

    const saveRef = React.useRef(saveNow);

    React.useEffect(() => {
        saveRef.current = saveNow;
    }, [saveNow]);

    React.useEffect(() => {
        if (!dirty) {
            return;
        }
        const timer = setTimeout(() => {
            void saveRef.current();
        }, 1500);
        return () => clearTimeout(timer);
    }, [draft, dirty]);

    React.useEffect(() => {
        const handler = (event: KeyboardEvent) => {
            if (
                (event.ctrlKey || event.metaKey) &&
                event.key.toLowerCase() === "s"
            ) {
                event.preventDefault();
                void saveRef.current();
                return;
            }
            if (event.key === "Escape" && zenMode) {
                setZenMode(false);
            }
        };
        window.addEventListener("keydown", handler);
        return () => window.removeEventListener("keydown", handler);
    }, [zenMode]);

    const markDirty = () => {
        setDirty(true);
        setSaveState("dirty");
    };

    const updateDraft = (patch: Partial<ChapterDraft>) => {
        draftRevisionRef.current += 1;
        setDraft((current) => (current ? { ...current, ...patch } : current));
        markDirty();
    };

    const handleSelectChapter = async (chapterId: number) => {
        if (chapterId === activeChapterId) {
            return;
        }
        if (dirty) {
            const saved = await saveRef.current();
            if (!saved) {
                return;
            }
        }
        setConflict(null);
        setActiveChapterId(chapterId);
    };

    /** Adopt an inline AI rewrite: local splice + immediate ai_pre_apply save. */
    const applyInlineReplacement = React.useCallback(
        async (payload: {
            replacementText: string;
            actionLabel: string;
            selectionStart: number;
            selectionEnd: number;
            citations?: Record<string, unknown>;
        }) => {
            if (!chapter || !draft || savingRef.current) {
                return;
            }
            const {
                replacementText,
                actionLabel,
                selectionStart,
                selectionEnd,
                citations,
            } = payload;
            const previousWords = chapter.word_count;
            const nextContent = `${draft.content.slice(0, selectionStart)}${replacementText}${draft.content.slice(selectionEnd)}`;
            draftRevisionRef.current += 1;
            const sentRevision = draftRevisionRef.current;
            setDraft((current) =>
                current ? { ...current, content: nextContent } : current,
            );
            setSelection(null);
            savingRef.current = true;
            setSaving(true);
            setSaveState("saving");
            setActionError(null);
            const updatePayload: ChapterUpdatePayload = {
                expected_version: chapter.version,
                content_md: nextContent,
                snapshot_trigger: "ai_pre_apply",
                snapshot_label: `AI ${actionLabel}前`,
            };
            if (citations && Object.keys(citations).length > 0) {
                updatePayload.citations_json = {
                    ...(chapter.citations_json ?? {}),
                    ...citations,
                };
            }
            try {
                const updated = await updateBookChapter(
                    bookId,
                    chapter.id,
                    updatePayload,
                );
                setChapter(updated);
                if (draftRevisionRef.current === sentRevision) {
                    setDraft(fromChapter(updated));
                    setDirty(false);
                    setSaveState("saved");
                } else {
                    setDirty(true);
                    setSaveState("dirty");
                }
                setOutline((current) =>
                    updateOutlineChapterMeta(current, updated.id, {
                        title: updated.title,
                        status: updated.status,
                        word_count: updated.word_count,
                        version: updated.version,
                    }),
                );
                setBook((current) =>
                    current
                        ? {
                              ...current,
                              total_word_count: Math.max(
                                  0,
                                  current.total_word_count -
                                      previousWords +
                                      updated.word_count,
                              ),
                          }
                        : current,
                );
            } catch (error) {
                if (error instanceof ChapterVersionConflictError) {
                    setConflict({
                        currentVersion: error.currentVersion,
                        message: error.message,
                    });
                    setSaveState("conflict");
                } else {
                    setSaveState("error");
                    setActionError(
                        error instanceof Error
                            ? error.message
                            : "AI 改写采纳失败",
                    );
                }
            } finally {
                savingRef.current = false;
                setSaving(false);
            }
        },
        [bookId, chapter, draft],
    );

    const insertAtCursor = React.useCallback((text: string) => {
        if (!text) {
            return;
        }
        setCaretRequest({ text, token: Date.now() });
    }, []);

    const appendToChapter = React.useCallback(
        (text: string) => {
            if (!text.trim() || !draft) {
                return;
            }
            updateDraft({
                content: `${draft.content.replace(/\s+$/, "")}\n\n${text.trim()}\n`,
            });
        },
        // eslint-disable-next-line react-hooks/exhaustive-deps
        [draft],
    );

    const insertSourceCitation = React.useCallback(
        (source: BookSourceRead) => {
            if (!source.citation_key) {
                return;
            }
            insertAtCursor(`[citation:${source.citation_key}]`);
            setChapter((current) =>
                current
                    ? {
                          ...current,
                          citations_json: {
                              ...(current.citations_json ?? {}),
                              [source.citation_key as string]: {
                                  source: "book_source",
                                  source_type: source.source_type,
                                  source_ref_id: source.source_ref_id,
                                  title: source.title,
                                  locator: source.locator ?? null,
                              },
                          },
                      }
                    : current,
            );
        },
        [insertAtCursor],
    );

    const startBookJob = React.useCallback(
        async (
            jobType: "draft_chapter" | "consistency_check" | "bible_sync",
            chapterId: number | null,
            params: Record<string, unknown> = {},
        ) => {
            if (!aiEnabled) {
                setActionError(
                    "写作 AI 已关闭（WRITING_AI_ENABLED=FALSE），后台任务不可用。",
                );
                return null;
            }
            try {
                const job = await createBookJob(bookId, {
                    job_type: jobType,
                    chapter_id: chapterId,
                    params,
                });
                setReviewRefresh((value) => value + 1);
                return job;
            } catch (error: unknown) {
                setActionError(
                    error instanceof Error
                        ? error.message
                        : "创建后台任务失败",
                );
                return null;
            }
        },
        [aiEnabled, bookId],
    );

    const handleRunConsistencyCheck = React.useCallback(() => {
        setCompanionOpen(true);
        setCompanionRequest({
            tab: "review",
            reviewSection: "consistency",
            token: Date.now(),
        });
        void startBookJob("consistency_check", chapter?.id ?? null, {
            scope: "chapter",
        });
    }, [chapter?.id, startBookJob]);

    const handleSyncBible = React.useCallback(() => {
        setCompanionOpen(true);
        setCompanionRequest({
            tab: "review",
            reviewSection: "proposals",
            token: Date.now(),
        });
        void startBookJob("bible_sync", chapter?.id ?? null, {});
    }, [chapter?.id, startBookJob]);

    const handleOpenExport = React.useCallback(() => {
        setCompanionOpen(true);
        setCompanionRequest({ tab: "export", token: Date.now() });
    }, []);

    const handleDraftChapter = React.useCallback(() => {
        if (chapter?.id == null) {
            setActionError("请先选择一个可写作的章节。");
            return;
        }
        void startBookJob("draft_chapter", chapter.id, {});
    }, [chapter?.id, startBookJob]);

    const handleJobsSettled = React.useCallback(() => {
        setReviewRefresh((value) => value + 1);
    }, []);

    const handleReviewChapterUpdated = React.useCallback(
        (updated: ChapterRead) => {
            setChapter((current) => {
                if (current && current.id !== updated.id) {
                    return current;
                }
                return updated;
            });
            if (chapter?.id === updated.id) {
                setDraft(fromChapter(updated));
                setDirty(false);
                setSaveState("saved");
            }
            setOutline((current) =>
                updateOutlineChapterMeta(current, updated.id, {
                    title: updated.title,
                    status: updated.status,
                    word_count: updated.word_count,
                    version: updated.version,
                }),
            );
            setBook((current) =>
                current
                    ? {
                          ...current,
                          total_word_count: Math.max(
                              0,
                              current.total_word_count -
                                  (chapter?.word_count ?? 0) +
                                  updated.word_count,
                          ),
                      }
                    : current,
            );
            setReviewRefresh((value) => value + 1);
        },
        [chapter?.id, chapter?.word_count],
    );

    const handleLocateIssue = React.useCallback(
        (targetChapterId: number, excerpt: string) => {
            if (!excerpt) {
                return;
            }
            setViewMode("edit");
            if (targetChapterId > 0 && targetChapterId !== activeChapterId) {
                setActiveChapterId(targetChapterId);
            }
            setLocateRequest({ text: excerpt, token: Date.now() });
        },
        [activeChapterId],
    );

    const handleCreateChapter = async (nodeKind: ChapterNodeKind) => {
        if (binderBusy) {
            return;
        }
        setBinderBusy(true);
        setActionError(null);
        try {
            const title =
                nodeKind === "part"
                    ? "新卷"
                    : nodeKind === "section"
                      ? "新节"
                      : "新章节";
            const created = await createBookChapter(bookId, {
                title,
                node_kind: nodeKind,
            });
            const tree = await getBookChapters(bookId);
            setOutline(tree);
            setBook((current) =>
                current
                    ? {
                          ...current,
                          total_chapters: current.total_chapters + 1,
                          total_word_count:
                              current.total_word_count +
                              (created.word_count ?? 0),
                      }
                    : current,
            );
            setActiveChapterId(created.id);
        } catch (error) {
            setActionError(
                error instanceof Error ? error.message : "新建章节失败",
            );
        } finally {
            setBinderBusy(false);
        }
    };

    const handleReorder = async (items: ChapterReorderItem[]) => {
        if (binderBusy) {
            return;
        }
        setBinderBusy(true);
        setActionError(null);
        try {
            const updated = await reorderBookChapters(bookId, items);
            if (updated.length > 0) {
                setOutline(updated);
            } else {
                setOutline(await getBookChapters(bookId));
            }
        } catch (error) {
            setActionError(
                error instanceof Error ? error.message : "调整大纲顺序失败",
            );
        } finally {
            setBinderBusy(false);
        }
    };

    const handleDeleteChapter = async () => {
        if (!pendingDelete || binderBusy) {
            return;
        }
        setBinderBusy(true);
        setActionError(null);
        try {
            const deleted = await deleteBookChapter(bookId, pendingDelete.id);
            const tree = await getBookChapters(bookId);
            setOutline(tree);
            setBook((current) =>
                current
                    ? {
                          ...current,
                          total_chapters: deleted.total_chapters,
                          total_word_count: deleted.total_word_count,
                      }
                    : current,
            );
            setPendingDelete(null);
            if (pendingDelete.id === activeChapterId) {
                setActiveChapterId(firstWritableId(tree));
            }
        } catch (error) {
            setActionError(
                error instanceof Error ? error.message : "删除章节失败",
            );
        } finally {
            setBinderBusy(false);
        }
    };

    const handleManualSnapshot = async () => {
        if (!chapter || snapshotting) {
            return;
        }
        setSnapshotting(true);
        setActionError(null);
        try {
            await createChapterSnapshot(bookId, chapter.id, "手动存档");
            setSnapshotSaved(true);
            if (snapshotSavedTimerRef.current) {
                clearTimeout(snapshotSavedTimerRef.current);
            }
            snapshotSavedTimerRef.current = setTimeout(() => {
                setSnapshotSaved(false);
            }, 2500);
        } catch (error) {
            setActionError(
                error instanceof Error ? error.message : "创建快照失败",
            );
        } finally {
            setSnapshotting(false);
        }
    };

    const handleRestored = (restored: ChapterRead) => {
        const previousWords = chapter?.word_count ?? 0;
        draftRevisionRef.current += 1;
        setChapter(restored);
        setDraft(fromChapter(restored));
        setDirty(false);
        setSaveState("saved");
        setConflict(null);
        setOutline((current) =>
            updateOutlineChapterMeta(current, restored.id, {
                title: restored.title,
                status: restored.status,
                word_count: restored.word_count,
                version: restored.version,
            }),
        );
        setBook((current) =>
            current
                ? {
                      ...current,
                      total_word_count: Math.max(
                          0,
                          current.total_word_count -
                              previousWords +
                              restored.word_count,
                      ),
                  }
                : current,
        );
    };

    const handleReloadLatest = () => {
        setConflict(null);
        setReloadToken((token) => token + 1);
    };

    const handleSaveBookMeta = async (
        event: React.FormEvent<HTMLFormElement>,
    ) => {
        event.preventDefault();
        if (!book || bookMetaSaving) {
            return;
        }
        const title = bookMetaForm.title.trim();
        if (!title) {
            setBookMetaError("书名不能为空");
            return;
        }
        const targetWords = Number.parseInt(bookMetaForm.targetWordCount, 10);
        if (!Number.isFinite(targetWords) || targetWords <= 0) {
            setBookMetaError("目标字数必须是正整数");
            return;
        }
        setBookMetaSaving(true);
        setBookMetaError(null);
        try {
            const updated = await updateBook(book.id, {
                title,
                subtitle: bookMetaForm.subtitle.trim() || null,
                author: bookMetaForm.author.trim() || null,
                target_word_count: targetWords,
                status: bookMetaForm.status as BookRead["status"] as never,
            });
            setBook(updated);
            setBookMetaOpen(false);
        } catch (error) {
            setBookMetaError(
                error instanceof Error ? error.message : "更新书籍失败",
            );
        } finally {
            setBookMetaSaving(false);
        }
    };

    if (loading) {
        return (
            <AppShell hideTopBar={false}>
                {() => (
                    <div className="flex min-h-0 flex-1 items-center justify-center gap-2 text-sm text-muted-foreground">
                        <Loader2 className="h-4 w-4 animate-spin text-primary" />
                        正在打开写作台…
                    </div>
                )}
            </AppShell>
        );
    }

    if (loadError || !book) {
        return (
            <AppShell hideTopBar={false}>
                {() => (
                    <div className="flex min-h-0 flex-1 items-center justify-center p-4">
                        <div className="max-w-md rounded-3xl border border-destructive/30 bg-destructive/10 p-8 text-center">
                            <AlertTriangle className="mx-auto h-6 w-6 text-destructive" />
                            <p className="mt-3 font-display text-lg text-foreground">
                                无法打开这本书
                            </p>
                            <p className="mt-2 text-sm text-muted-foreground">
                                {loadError ?? "书稿不存在或已被删除"}
                            </p>
                            <Button
                                type="button"
                                className="mt-4 rounded-full"
                                onClick={() => router.push("/books")}
                            >
                                返回书架
                            </Button>
                        </div>
                    </div>
                )}
            </AppShell>
        );
    }

    const statusMeta = bookStatusMeta(book.status);
    const liveWordCount = draft
        ? estimateChapterWords(draft.content)
        : (chapter?.word_count ?? 0);
    const citationCount = chapter
        ? Object.keys(chapter.citations_json ?? {}).length
        : 0;
    const chapterLabel = chapter
        ? `${chapterKeyOf(outline, chapter.id) ?? chapter.chapter_key} · ${
              statusMeta.label
          }`
        : null;

    return (
        <AppShell hideTopBar={zenMode}>
            {() => (
                <div className="flex h-full min-h-0 flex-col">
                    <BookToolbar
                        bookTitle={book.title}
                        bookType={book.book_type}
                        chapterLabel={chapterLabel}
                        viewMode={viewMode}
                        onViewModeChange={setViewMode}
                        saveState={saveState}
                        version={chapter?.version ?? null}
                        wordCount={liveWordCount}
                        bookWordCount={book.total_word_count}
                        onBack={() => router.push("/books")}
                        onEditBook={() => setBookMetaOpen(true)}
                        onCreateSnapshot={handleManualSnapshot}
                        onOpenSnapshots={() => setSnapshotOpen(true)}
                        onToggleZenMode={() => setZenMode((value) => !value)}
                        zenMode={zenMode}
                        snapshotting={snapshotting}
                        snapshotSaved={snapshotSaved}
                        companionOpen={companionOpen}
                        onToggleCompanion={() =>
                            setCompanionOpen((value) => !value)
                        }
                        onOpenStyleGuide={() => setStyleGuideOpen(true)}
                        aiEnabled={aiEnabled}
                        onRunConsistencyCheck={handleRunConsistencyCheck}
                        onSyncBible={handleSyncBible}
                        exportEnabled={exportEnabled}
                        onOpenExport={handleOpenExport}
                        jobsBadge={
                            <BookJobsBadge
                                bookId={bookId}
                                refreshToken={reviewRefresh}
                                onJobsSettled={handleJobsSettled}
                                onError={(message) => setActionError(message)}
                            />
                        }
                    />

                    {conflict ? (
                        <div
                            role="alert"
                            className="flex flex-wrap items-center justify-between gap-2 border-b border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive"
                        >
                            <span className="flex items-center gap-1.5">
                                <AlertTriangle className="h-3.5 w-3.5" />
                                版本冲突：{conflict.message}
                                {conflict.currentVersion > 0
                                    ? `（服务器当前 v${conflict.currentVersion}）`
                                    : ""}
                            </span>
                            <div className="flex items-center gap-1.5">
                                <Button
                                    type="button"
                                    size="sm"
                                    className="h-7 rounded-full px-2.5 text-[11px]"
                                    onClick={handleReloadLatest}
                                >
                                    重新加载最新版本
                                </Button>
                                <Button
                                    type="button"
                                    variant="ghost"
                                    size="icon"
                                    className="h-7 w-7 rounded-full"
                                    aria-label="关闭冲突提示"
                                    onClick={() => setConflict(null)}
                                >
                                    <X className="h-3.5 w-3.5" />
                                </Button>
                            </div>
                        </div>
                    ) : null}

                    {actionError ? (
                        <div
                            role="alert"
                            className="flex items-center justify-between gap-2 border-b border-amber-500/30 bg-amber-500/10 px-3 py-1.5 text-[11px] text-amber-800 dark:text-amber-200"
                        >
                            <span>{actionError}</span>
                            <button
                                type="button"
                                aria-label="关闭操作提示"
                                onClick={() => setActionError(null)}
                            >
                                <X className="h-3 w-3" />
                            </button>
                        </div>
                    ) : null}

                    <div className="flex min-h-0 flex-1 gap-2 p-2">
                        {!zenMode ? (
                            <BookBinderSidebar
                                book={book}
                                outline={outline}
                                activeChapterId={activeChapterId}
                                collapsed={binderCollapsed}
                                onToggleCollapsed={() =>
                                    setBinderCollapsed((value) => !value)
                                }
                                onSelectChapter={(id) =>
                                    void handleSelectChapter(id)
                                }
                                onCreateChapter={(kind) =>
                                    void handleCreateChapter(kind)
                                }
                                onReorder={(items) => void handleReorder(items)}
                                onDeleteChapter={setPendingDelete}
                                busy={binderBusy}
                                onBookUpdated={(updated) => setBook(updated)}
                                onOpenStyleGuide={() => setStyleGuideOpen(true)}
                                onError={(message) => setActionError(message)}
                                sourcesRefreshToken={sourcesRefresh}
                                onInsertSourceCitation={insertSourceCitation}
                                onOpenCitation={(key) => {
                                    setCitationId(key);
                                    setCitationEntry(null);
                                }}
                            />
                        ) : null}

                        <main className="flex min-h-0 flex-1 flex-col gap-2 rounded-2xl border border-border/70 bg-card/30 p-2">
                            {chapterLoading ? (
                                <div className="flex flex-1 items-center justify-center gap-2 text-sm text-muted-foreground">
                                    <Loader2 className="h-4 w-4 animate-spin text-primary" />
                                    正在加载章节…
                                </div>
                            ) : draft && chapter ? (
                                <ChapterEditorPane
                                    title={draft.title}
                                    onTitleChange={(value) =>
                                        updateDraft({ title: value })
                                    }
                                    content={draft.content}
                                    onContentChange={(value) =>
                                        updateDraft({ content: value })
                                    }
                                    viewMode={viewMode}
                                    status={draft.status}
                                    onStatusChange={(value) =>
                                        updateDraft({ status: value })
                                    }
                                    targetWordCount={draft.targetWordCount}
                                    onTargetWordCountChange={(value) =>
                                        updateDraft({ targetWordCount: value })
                                    }
                                    outlineBrief={draft.outlineBrief}
                                    onOutlineBriefChange={(value) =>
                                        updateDraft({ outlineBrief: value })
                                    }
                                    beats={draft.beats}
                                    onBeatsChange={(beats) =>
                                        updateDraft({ beats })
                                    }
                                    beatsExpanded={beatsExpanded}
                                    onToggleBeats={() =>
                                        setBeatsExpanded((value) => !value)
                                    }
                                    wordCount={liveWordCount}
                                    citationCount={citationCount}
                                    saving={saving}
                                    onSelectionChange={setSelection}
                                    onDraftChapter={handleDraftChapter}
                                    locateExcerpt={locateRequest}
                                    onLocateHandled={() => setLocateRequest(null)}
                                    sourceSuggestions={sources
                                        .filter((source) => source.citation_key)
                                        .map((source) => ({
                                            citation_key: source.citation_key as string,
                                            title: source.title,
                                        }))}
                                    caretRequest={caretRequest}
                                    onCaretHandled={() => setCaretRequest(null)}
                                    selectionBar={
                                        aiEnabled &&
                                        selection &&
                                        selection.text.trim() ? (
                                            <InlineAiDiffBar
                                                bookId={bookId}
                                                chapterId={chapter.id}
                                                selectedText={selection.text}
                                                selectionStart={selection.start}
                                                selectionEnd={selection.end}
                                                onAdopt={(payload) => {
                                                    void applyInlineReplacement(
                                                        payload,
                                                    );
                                                }}
                                                onDismiss={() =>
                                                    setSelection(null)
                                                }
                                            />
                                        ) : null
                                    }
                                />
                            ) : (
                                <div className="flex flex-1 flex-col items-center justify-center gap-2 text-sm text-muted-foreground">
                                    <p>这本书还没有可写作的章节。</p>
                                    <Button
                                        type="button"
                                        className="gap-1 rounded-full"
                                        onClick={() =>
                                            void handleCreateChapter("chapter")
                                        }
                                    >
                                        <Plus className="h-3.5 w-3.5" />
                                        新建第一章
                                    </Button>
                                </div>
                            )}
                        </main>

                        {companionOpen ? (
                            <BookCompanionDrawer
                                book={book}
                                chapterId={chapter?.id ?? null}
                                chapterTitle={chapter?.title ?? null}
                                aiEnabled={aiEnabled}
                                open={companionOpen}
                                onClose={() => setCompanionOpen(false)}
                                onInsertAtCursor={insertAtCursor}
                                onAppendToChapter={appendToChapter}
                                onCitationClick={(id, entry) => {
                                    setCitationId(id);
                                    setCitationEntry(entry ?? null);
                                }}
                                expectedVersion={chapter?.version ?? null}
                                refreshToken={reviewRefresh}
                                requestedTab={companionRequest}
                                onChapterUpdated={handleReviewChapterUpdated}
                                onReviewSettled={handleJobsSettled}
                                onLocateIssue={handleLocateIssue}
                                onJobCreated={() =>
                                    setReviewRefresh((value) => value + 1)
                                }
                                exportEnabled={exportEnabled}
                                exportFormats={exportFormats}
                                linkedReaderItemId={
                                    book.linked_reader_item_id ?? null
                                }
                                onReaderItemLinked={(readerItemId) =>
                                    setBook((current) =>
                                        current
                                            ? {
                                                  ...current,
                                                  linked_reader_item_id:
                                                      readerItemId,
                                              }
                                            : current,
                                    )
                                }
                            />
                        ) : null}
                    </div>

                    <SnapshotDiffModal
                        open={snapshotOpen}
                        bookId={bookId}
                        chapterId={chapter?.id ?? 0}
                        chapterTitle={chapter?.title ?? book.title}
                        onClose={() => setSnapshotOpen(false)}
                        onRestored={handleRestored}
                    />

                    <StyleGuideModal
                        book={book}
                        open={styleGuideOpen}
                        onClose={() => setStyleGuideOpen(false)}
                        onSaved={(updated) => setBook(updated)}
                        onError={(message) => setActionError(message)}
                    />

                    <CitationDrawer
                        citationId={citationId}
                        citation={citationEntry}
                        sourceEntry={
                            citationId
                                ? (sources.find(
                                      (item) =>
                                          item.citation_key === citationId,
                                  ) ?? null)
                                : null
                        }
                        searchSpaceId={book.search_space_id}
                        onSaveToBook={(source) => setSendToBook(source)}
                        onClose={() => {
                            setCitationId(null);
                            setCitationEntry(null);
                        }}
                    />

                    <SendToBookModal
                        open={sendToBook !== null}
                        searchSpaceId={book.search_space_id}
                        initialSource={sendToBook ?? EMPTY_SEND_TO_BOOK}
                        onClose={() => setSendToBook(null)}
                        onSaved={(saved) => {
                            setSources((current) => [
                                ...current.filter((item) => item.id !== saved.id),
                                saved,
                            ]);
                            setSourcesRefresh((value) => value + 1);
                        }}
                    />

                    {pendingDelete ? (
                        <div
                            className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm"
                            onClick={() => setPendingDelete(null)}
                        >
                            <div
                                role="dialog"
                                aria-modal="true"
                                aria-label="删除章节确认"
                                className="w-full max-w-sm space-y-3 rounded-3xl border border-border/70 bg-background p-6 text-center shadow-2xl"
                                onClick={(event) => event.stopPropagation()}
                            >
                                <p className="font-display text-lg text-foreground">
                                    删除《{pendingDelete.title}》？
                                </p>
                                <p className="text-xs leading-5 text-muted-foreground">
                                    该节点及其所有子节点、快照都会一并删除，且无法恢复。
                                </p>
                                <div className="flex justify-center gap-2 pt-1">
                                    <Button
                                        type="button"
                                        variant="outline"
                                        className="rounded-full"
                                        onClick={() => setPendingDelete(null)}
                                    >
                                        取消
                                    </Button>
                                    <Button
                                        type="button"
                                        variant="destructive"
                                        className="rounded-full"
                                        disabled={binderBusy}
                                        onClick={handleDeleteChapter}
                                    >
                                        {binderBusy ? "删除中…" : "确认删除"}
                                    </Button>
                                </div>
                            </div>
                        </div>
                    ) : null}

                    {bookMetaOpen ? (
                        <div
                            className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm"
                            onClick={() => setBookMetaOpen(false)}
                        >
                            <form
                                role="dialog"
                                aria-modal="true"
                                aria-label="书籍信息与文风基础"
                                onSubmit={handleSaveBookMeta}
                                className="w-full max-w-md space-y-3 rounded-3xl border border-border/70 bg-background p-6 shadow-2xl"
                                onClick={(event) => event.stopPropagation()}
                            >
                                <h2 className="font-display text-lg text-foreground">
                                    书籍信息与文风基础
                                </h2>
                                <div className="space-y-3 text-sm">
                                    <label className="block space-y-1.5">
                                        <span className="text-xs font-semibold text-muted-foreground">
                                            书名
                                        </span>
                                        <input
                                            value={bookMetaForm.title}
                                            onChange={(event) =>
                                                setBookMetaForm((current) => ({
                                                    ...current,
                                                    title: event.target.value,
                                                }))
                                            }
                                            aria-label="书籍书名"
                                            className="w-full rounded-2xl border border-border/70 bg-background px-3.5 py-2"
                                        />
                                    </label>
                                    <label className="block space-y-1.5">
                                        <span className="text-xs font-semibold text-muted-foreground">
                                            副标题
                                        </span>
                                        <input
                                            value={bookMetaForm.subtitle}
                                            onChange={(event) =>
                                                setBookMetaForm((current) => ({
                                                    ...current,
                                                    subtitle: event.target.value,
                                                }))
                                            }
                                            aria-label="书籍副标题"
                                            className="w-full rounded-2xl border border-border/70 bg-background px-3.5 py-2"
                                        />
                                    </label>
                                    <label className="block space-y-1.5">
                                        <span className="text-xs font-semibold text-muted-foreground">
                                            作者署名
                                        </span>
                                        <input
                                            value={bookMetaForm.author}
                                            onChange={(event) =>
                                                setBookMetaForm((current) => ({
                                                    ...current,
                                                    author: event.target.value,
                                                }))
                                            }
                                            aria-label="书籍作者"
                                            className="w-full rounded-2xl border border-border/70 bg-background px-3.5 py-2"
                                        />
                                    </label>
                                    <div className="grid grid-cols-2 gap-3">
                                        <label className="block space-y-1.5">
                                            <span className="text-xs font-semibold text-muted-foreground">
                                                目标字数
                                            </span>
                                            <input
                                                type="number"
                                                min={1000}
                                                step={1000}
                                                value={
                                                    bookMetaForm.targetWordCount
                                                }
                                                onChange={(event) =>
                                                    setBookMetaForm(
                                                        (current) => ({
                                                            ...current,
                                                            targetWordCount:
                                                                event.target
                                                                    .value,
                                                        }),
                                                    )
                                                }
                                                aria-label="书籍目标字数"
                                                className="w-full rounded-2xl border border-border/70 bg-background px-3.5 py-2"
                                            />
                                        </label>
                                        <label className="block space-y-1.5">
                                            <span className="text-xs font-semibold text-muted-foreground">
                                                书籍状态
                                            </span>
                                            <select
                                                value={bookMetaForm.status}
                                                onChange={(event) =>
                                                    setBookMetaForm(
                                                        (current) => ({
                                                            ...current,
                                                            status: event.target
                                                                .value,
                                                        }),
                                                    )
                                                }
                                                aria-label="书籍状态"
                                                className="w-full rounded-2xl border border-border/70 bg-background px-3.5 py-2"
                                            >
                                                <option value="planning">
                                                    构思中
                                                </option>
                                                <option value="drafting">
                                                    起草中
                                                </option>
                                                <option value="revising">
                                                    修订中
                                                </option>
                                                <option value="completed">
                                                    已完稿
                                                </option>
                                                <option value="archived">
                                                    已归档
                                                </option>
                                            </select>
                                        </label>
                                    </div>
                                    <p className="text-[11px] text-muted-foreground">
                                        文风指南与真相库维度将在 M2 落地；当前保存的是书目元信息。
                                    </p>
                                </div>
                                {bookMetaError ? (
                                    <p
                                        role="alert"
                                        className="text-xs text-destructive"
                                    >
                                        {bookMetaError}
                                    </p>
                                ) : null}
                                <div className="flex justify-end gap-2 pt-1">
                                    <Button
                                        type="button"
                                        variant="outline"
                                        className="rounded-full"
                                        onClick={() => setBookMetaOpen(false)}
                                    >
                                        取消
                                    </Button>
                                    <Button
                                        type="submit"
                                        className="rounded-full"
                                        disabled={bookMetaSaving}
                                    >
                                        {bookMetaSaving ? "保存中…" : "保存"}
                                    </Button>
                                </div>
                            </form>
                        </div>
                    ) : null}
                </div>
            )}
        </AppShell>
    );
}

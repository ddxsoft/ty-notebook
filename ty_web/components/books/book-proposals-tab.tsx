"use client";

import * as React from "react";
import { AlertTriangle, Check, Loader2, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
    applyBookProposal,
    getBookProposals,
    rejectBookProposal,
    type ProposalApplyResponse,
    type ProposalRead,
} from "@/lib/api";

export interface BookProposalsTabProps {
    bookId: number;
    chapterId?: number | null;
    expectedVersion?: number | null;
    aiEnabled?: boolean;
    refreshToken?: number;
    onApplied?: (result: ProposalApplyResponse) => void;
    onRejected?: (proposal: ProposalRead) => void;
    onPendingCountChange?: (count: number) => void;
    onError?: (message: string) => void;
}

function asText(value: unknown): string {
    return typeof value === "string" ? value : "";
}

function payloadSummary(payload: Record<string, unknown>): string {
    for (const key of ["summary", "content_md", "replacement_text"]) {
        const text = asText(payload[key]);
        if (text.trim()) {
            return text.trim();
        }
    }
    return "";
}

export function BookProposalsTab({
    bookId,
    chapterId,
    expectedVersion,
    aiEnabled = true,
    refreshToken = 0,
    onApplied,
    onRejected,
    onPendingCountChange,
    onError,
}: BookProposalsTabProps) {
    const [items, setItems] = React.useState<ProposalRead[]>([]);
    const [scope, setScope] = React.useState<"all" | "chapter">("all");
    const [loading, setLoading] = React.useState(false);
    const [busyId, setBusyId] = React.useState<number | null>(null);
    const [error, setError] = React.useState<string | null>(null);
    const [summaryDrafts, setSummaryDrafts] = React.useState<
        Record<number, string>
    >({});

    const load = React.useCallback(async () => {
        setLoading(true);
        setError(null);
        try {
            const result = await getBookProposals(bookId, {
                status: "pending",
                chapterId:
                    scope === "chapter" && chapterId != null
                        ? chapterId
                        : undefined,
            });
            setItems(result.items);
            onPendingCountChange?.(result.pending_count);
        } catch (err: unknown) {
            const message =
                err instanceof Error ? err.message : "无法读取待审提案";
            setError(message);
            onError?.(message);
        } finally {
            setLoading(false);
        }
    }, [bookId, chapterId, onError, onPendingCountChange, scope]);

    React.useEffect(() => {
        void load();
    }, [load, refreshToken]);

    const removeItem = (proposalId: number) => {
        setItems((current) => current.filter((item) => item.id !== proposalId));
    };

    const apply = async (proposal: ProposalRead) => {
        setBusyId(proposal.id);
        setError(null);
        try {
            const payload: {
                expected_version?: number | null;
                payload_override?: Record<string, unknown>;
            } = {};
            if (
                typeof expectedVersion === "number" &&
                proposal.proposal_type === "chapter_patch" &&
                proposal.chapter_id != null &&
                proposal.chapter_id === chapterId
            ) {
                payload.expected_version = expectedVersion;
            }
            if (proposal.proposal_type === "summary_update") {
                const draft = summaryDrafts[proposal.id];
                if (typeof draft === "string" && draft.trim()) {
                    payload.payload_override = { summary: draft.trim() };
                }
            }
            const result = await applyBookProposal(bookId, proposal.id, payload);
            removeItem(proposal.id);
            onApplied?.(result);
        } catch (err: unknown) {
            const message =
                err instanceof Error ? err.message : "采纳提案失败";
            setError(message);
            onError?.(message);
        } finally {
            setBusyId(null);
        }
    };

    const reject = async (proposal: ProposalRead) => {
        setBusyId(proposal.id);
        setError(null);
        try {
            const rejected = await rejectBookProposal(bookId, proposal.id);
            removeItem(proposal.id);
            onRejected?.(rejected);
        } catch (err: unknown) {
            const message =
                err instanceof Error ? err.message : "拒绝提案失败";
            setError(message);
            onError?.(message);
        } finally {
            setBusyId(null);
        }
    };

    const renderPreview = (proposal: ProposalRead) => {
        const payload = proposal.payload ?? {};
        if (proposal.proposal_type === "chapter_patch") {
            const original = asText(payload.original_excerpt);
            const replacement = payloadSummary(payload);
            const mode = asText(payload.mode) || "append";
            return (
                <div className="space-y-1">
                    <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-muted-foreground">
                        改写模式 {mode}
                    </p>
                    {original ? (
                        <p className="rounded-lg border border-destructive/20 bg-destructive/5 p-1.5 text-[10px] leading-4 text-destructive line-through">
                            {original}
                        </p>
                    ) : null}
                    {replacement ? (
                        <p className="rounded-lg border border-emerald-500/20 bg-emerald-500/5 p-1.5 text-[10px] leading-4 text-emerald-800 dark:text-emerald-200">
                            {replacement}
                        </p>
                    ) : null}
                </div>
            );
        }
        if (
            proposal.proposal_type === "entity_create" ||
            proposal.proposal_type === "entity_update"
        ) {
            return (
                <div className="space-y-1 text-[10px] leading-4 text-muted-foreground">
                    <p>
                        {asText(payload.entity_type) || "entity"} ·{" "}
                        <span className="font-semibold text-foreground">
                            {asText(payload.name) || "（未命名）"}
                        </span>
                    </p>
                    {asText(payload.summary) ? (
                        <p>{asText(payload.summary)}</p>
                    ) : null}
                    {payload.attributes &&
                    typeof payload.attributes === "object" ? (
                        <pre className="overflow-x-auto rounded-lg bg-muted/50 p-1.5 text-[9px]">
                            {JSON.stringify(payload.attributes, null, 2)}
                        </pre>
                    ) : null}
                </div>
            );
        }
        if (proposal.proposal_type === "summary_update") {
            const value =
                summaryDrafts[proposal.id] ?? asText(payload.summary);
            return (
                <textarea
                    aria-label={`提案摘要 ${proposal.title}`}
                    value={value}
                    onChange={(event) =>
                        setSummaryDrafts((current) => ({
                            ...current,
                            [proposal.id]: event.target.value,
                        }))
                    }
                    rows={3}
                    className="w-full resize-y rounded-lg border border-border/60 bg-background px-2 py-1 text-[10px] leading-4"
                />
            );
        }
        const chapters = payload.chapters;
        const isAppend = asText(payload.mode) === "append";
        const pendingSources = Array.isArray(payload.sources_to_create)
            ? payload.sources_to_create.length
            : 0;
        return (
            <div className="space-y-1.5 text-[10px] text-muted-foreground">
                <div className="flex flex-wrap items-center gap-1.5">
                    {isAppend && (
                        <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[9px] font-semibold text-emerald-700">
                            仅追加（不覆盖既有章节）
                        </span>
                    )}
                    {pendingSources > 0 && (
                        <span className="rounded-full border border-primary/25 bg-primary/10 px-2 py-0.5 text-[9px] text-primary">
                            采纳后同步入库 {pendingSources} 条素材
                        </span>
                    )}
                </div>
                {Array.isArray(chapters)
                    ? chapters.map((chapter, index) => {
                          const row = chapter as Record<string, unknown>;
                          const level = Number(row.level ?? 1);
                          const title =
                              asText(row.title) ||
                              asText(row.chapter_key) ||
                              `章节 ${index + 1}`;
                          return (
                              <p
                                  key={index}
                                  style={{
                                      paddingLeft: `${Math.max(0, level - 1) * 12}px`,
                                  }}
                              >
                                  <span className="mr-1 font-mono text-[9px] opacity-70">
                                      [{asText(row.node_kind) || "chapter"}]
                                  </span>
                                  {title}
                              </p>
                          );
                      })
                    : null}
            </div>
        );
    };

    return (
        <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3">
            <div className="flex items-center justify-between gap-2">
                <p className="text-[11px] font-semibold text-foreground">
                    待审提案 {items.length}
                </p>
                <div className="flex items-center gap-1">
                    {chapterId != null ? (
                        <div className="flex rounded-full border border-border/60 bg-background/60 p-0.5 text-[10px]">
                            <button
                                type="button"
                                aria-pressed={scope === "all"}
                                onClick={() => setScope("all")}
                                className={
                                    scope === "all"
                                        ? "rounded-full bg-primary/10 px-2 py-0.5 font-semibold text-primary"
                                        : "rounded-full px-2 py-0.5 text-muted-foreground"
                                }
                            >
                                全书
                            </button>
                            <button
                                type="button"
                                aria-pressed={scope === "chapter"}
                                onClick={() => setScope("chapter")}
                                className={
                                    scope === "chapter"
                                        ? "rounded-full bg-primary/10 px-2 py-0.5 font-semibold text-primary"
                                        : "rounded-full px-2 py-0.5 text-muted-foreground"
                                }
                            >
                                本章
                            </button>
                        </div>
                    ) : null}
                    <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-6 rounded-full px-2 text-[10px]"
                        onClick={() => void load()}
                        disabled={loading}
                    >
                        {loading ? "刷新中…" : "刷新"}
                    </Button>
                </div>
            </div>

            {!aiEnabled ? (
                <p className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-[10px] leading-4 text-amber-800 dark:text-amber-200">
                    写作 AI 已关闭，后台起草与体检不可用；既有提案仍可手动采纳或拒绝。
                </p>
            ) : null}

            {error ? (
                <p role="alert" className="text-[10px] text-destructive">
                    {error}
                </p>
            ) : null}

            {loading && items.length === 0 ? (
                <p className="flex items-center gap-1.5 text-[10px] text-muted-foreground">
                    <Loader2 className="h-3 w-3 animate-spin" />
                    正在加载待审提案…
                </p>
            ) : items.length === 0 ? (
                <p className="rounded-xl border border-dashed border-border/70 bg-background/40 p-3 text-[10px] text-muted-foreground">
                    暂无待审提案。AI 起草、体检修复与真相库同步都会先进入这里。
                </p>
            ) : (
                <ul className="space-y-2">
                    {items.map((proposal) => (
                        <li
                            key={proposal.id}
                            data-testid={`proposal-card-${proposal.id}`}
                            className="space-y-1.5 rounded-2xl border border-border/70 bg-background/70 p-2.5"
                        >
                            <div className="flex items-start justify-between gap-1">
                                <div className="min-w-0">
                                    <p className="truncate text-[11px] font-semibold text-foreground">
                                        {proposal.title}
                                    </p>
                                    <p className="text-[9px] text-muted-foreground">
                                        {proposal.proposal_type}
                                    </p>
                                </div>
                                <span className="shrink-0 rounded-full border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 text-[9px] font-semibold text-amber-700 dark:text-amber-200">
                                    待审
                                </span>
                            </div>
                            <p className="text-[10px] leading-4 text-muted-foreground">
                                {proposal.rationale}
                            </p>
                            {renderPreview(proposal)}
                            <div className="flex items-center gap-1">
                                <Button
                                    type="button"
                                    size="sm"
                                    className="h-6 gap-1 rounded-full px-2 text-[10px]"
                                    aria-label={`采纳提案 ${proposal.title}`}
                                    disabled={busyId === proposal.id}
                                    onClick={() => void apply(proposal)}
                                >
                                    <Check className="h-2.5 w-2.5" />
                                    采纳
                                </Button>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    className="h-6 gap-1 rounded-full px-2 text-[10px]"
                                    aria-label={`拒绝提案 ${proposal.title}`}
                                    disabled={busyId === proposal.id}
                                    onClick={() => void reject(proposal)}
                                >
                                    <X className="h-2.5 w-2.5" />
                                    拒绝
                                </Button>
                            </div>
                        </li>
                    ))}
                </ul>
            )}

            {error && /409|冲突|version/i.test(error) ? (
                <p className="flex items-center gap-1 rounded-xl border border-destructive/30 bg-destructive/10 px-2 py-1.5 text-[10px] text-destructive">
                    <AlertTriangle className="h-3 w-3" />
                    版本冲突：正文已被其他窗口更新，请刷新后重试。
                </p>
            ) : null}
        </div>
    );
}

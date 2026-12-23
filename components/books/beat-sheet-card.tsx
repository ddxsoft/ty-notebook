"use client";

import * as React from "react";
import {
    ChevronDown,
    ChevronRight,
    ListChecks,
    Plus,
    Sparkles,
    X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { BeatItem, ChapterStatus } from "@/lib/api/books";
import { CHAPTER_STATUS_META, CHAPTER_STATUS_ORDER } from "./book-meta";

interface BeatSheetCardProps {
    expanded: boolean;
    onToggle: () => void;
    status: string;
    onStatusChange: (status: ChapterStatus) => void;
    targetWordCount: number | null;
    onTargetWordCountChange: (value: number | null) => void;
    outlineBrief: string;
    onOutlineBriefChange: (value: string) => void;
    beats: BeatItem[];
    onBeatsChange: (beats: BeatItem[]) => void;
    onDraftChapter?: () => void;
}

function newBeat(index: number): BeatItem {
    return {
        id: `beat-${Date.now()}-${index}`,
        heading: "新节拍",
        goal: "",
        key_points: [],
        target_words: 500,
        required_citations: [],
        done: false,
    };
}

export function BeatSheetCard({
    expanded,
    onToggle,
    status,
    onStatusChange,
    targetWordCount,
    onTargetWordCountChange,
    outlineBrief,
    onOutlineBriefChange,
    beats,
    onBeatsChange,
    onDraftChapter,
}: BeatSheetCardProps) {
    const updateBeat = (index: number, patch: Partial<BeatItem>) => {
        onBeatsChange(
            beats.map((beat, current) =>
                current === index ? { ...beat, ...patch } : beat,
            ),
        );
    };

    return (
        <section className="rounded-2xl border border-border/70 bg-card/50">
            <button
                type="button"
                aria-expanded={expanded}
                onClick={onToggle}
                className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left"
            >
                <span className="flex min-w-0 items-center gap-1.5 text-xs font-semibold text-foreground">
                    {expanded ? (
                        <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
                    ) : (
                        <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
                    )}
                    <ListChecks className="h-3.5 w-3.5 text-primary" />
                    本章细纲与节拍
                    <span className="rounded-full bg-muted px-1.5 py-0.5 text-[10px] font-normal text-muted-foreground">
                        {beats.filter((beat) => beat.done).length}/{beats.length}
                    </span>
                </span>
                <span className="truncate text-[11px] text-muted-foreground">
                    {beats.length === 0
                        ? "尚未拆解节拍"
                        : beats.find((beat) => !beat.done)?.heading ??
                          "全部节拍已完成"}
                </span>
            </button>

            {expanded ? (
                <div className="space-y-3 border-t border-border/60 px-3 py-3">
                    {onDraftChapter ? (
                        <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="h-7 w-full gap-1.5 rounded-full text-[11px]"
                            aria-label="按细纲 AI 起草本章"
                            onClick={onDraftChapter}
                        >
                            <Sparkles className="h-3 w-3 text-primary" />
                            按细纲 AI 起草本章
                        </Button>
                    ) : null}
                    <div className="grid gap-2 sm:grid-cols-2">
                        <label className="space-y-1 text-[11px] text-muted-foreground">
                            <span>本章状态</span>
                            <select
                                aria-label="本章状态"
                                value={status}
                                onChange={(event) =>
                                    onStatusChange(
                                        event.target.value as ChapterStatus,
                                    )
                                }
                                className="w-full rounded-full border border-border/70 bg-background px-3 py-1.5 text-xs text-foreground"
                            >
                                {CHAPTER_STATUS_ORDER.map((value) => (
                                    <option key={value} value={value}>
                                        {CHAPTER_STATUS_META[value].label}
                                    </option>
                                ))}
                            </select>
                        </label>
                        <label className="space-y-1 text-[11px] text-muted-foreground">
                            <span>本章目标字数</span>
                            <input
                                aria-label="本章目标字数"
                                type="number"
                                min={100}
                                step={100}
                                value={targetWordCount ?? ""}
                                onChange={(event) => {
                                    const raw = event.target.value;
                                    onTargetWordCountChange(
                                        raw === ""
                                            ? null
                                            : Number.parseInt(raw, 10),
                                    );
                                }}
                                className="w-full rounded-full border border-border/70 bg-background px-3 py-1.5 text-xs text-foreground"
                            />
                        </label>
                    </div>

                    <label className="block space-y-1 text-[11px] text-muted-foreground">
                        <span>本章细纲简述</span>
                        <textarea
                            aria-label="本章细纲简述"
                            value={outlineBrief}
                            onChange={(event) =>
                                onOutlineBriefChange(event.target.value)
                            }
                            rows={2}
                            placeholder="用一两句话说明本章要解决的问题与承上启下关系"
                            className="w-full resize-y rounded-xl border border-border/70 bg-background px-3 py-2 text-xs leading-5 text-foreground outline-none focus:border-primary/60"
                        />
                    </label>

                    <div className="space-y-2">
                        <div className="flex items-center justify-between">
                            <span className="text-[11px] font-semibold text-muted-foreground">
                                节拍清单
                            </span>
                            <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                className="h-7 gap-1 rounded-full px-2 text-[11px]"
                                onClick={() =>
                                    onBeatsChange([...beats, newBeat(beats.length)])
                                }
                            >
                                <Plus className="h-3 w-3" />
                                新增节拍
                            </Button>
                        </div>

                        {beats.length === 0 ? (
                            <p className="rounded-xl border border-dashed border-border/70 bg-background/40 px-3 py-2 text-[11px] text-muted-foreground">
                                还没有节拍。把本章拆成 3-6 个可执行的小节拍，写作时逐条勾选。
                            </p>
                        ) : (
                            <ul className="space-y-1.5">
                                {beats.map((beat, index) => (
                                    <li
                                        key={beat.id ?? `${index}`}
                                        className={cn(
                                            "flex items-start gap-2 rounded-xl border px-2.5 py-2",
                                            beat.done
                                                ? "border-border/50 bg-muted/40"
                                                : "border-border/70 bg-background",
                                        )}
                                    >
                                        <input
                                            type="checkbox"
                                            aria-label={`节拍完成 ${index + 1}`}
                                            checked={Boolean(beat.done)}
                                            onChange={(event) =>
                                                updateBeat(index, {
                                                    done: event.target.checked,
                                                })
                                            }
                                            className="mt-1 h-3.5 w-3.5 rounded border-border"
                                        />
                                        <div className="min-w-0 flex-1 space-y-1">
                                            <input
                                                aria-label={`节拍标题 ${index + 1}`}
                                                value={beat.heading}
                                                onChange={(event) =>
                                                    updateBeat(index, {
                                                        heading:
                                                            event.target.value,
                                                    })
                                                }
                                                className={cn(
                                                    "w-full rounded-lg border border-transparent bg-transparent px-1 py-0.5 text-xs font-semibold outline-none focus:border-border/70",
                                                    beat.done &&
                                                        "text-muted-foreground line-through",
                                                )}
                                            />
                                            <div className="flex flex-wrap items-center gap-1.5">
                                                <input
                                                    aria-label={`节拍目标 ${index + 1}`}
                                                    value={beat.goal ?? ""}
                                                    onChange={(event) =>
                                                        updateBeat(index, {
                                                            goal: event.target
                                                                .value,
                                                        })
                                                    }
                                                    placeholder="这个节拍要完成什么"
                                                    className="min-w-0 flex-1 rounded-lg border border-transparent bg-transparent px-1 py-0.5 text-[11px] text-muted-foreground outline-none focus:border-border/70"
                                                />
                                                <input
                                                    aria-label={`节拍目标字数 ${index + 1}`}
                                                    type="number"
                                                    min={100}
                                                    step={100}
                                                    value={
                                                        beat.target_words ?? ""
                                                    }
                                                    onChange={(event) =>
                                                        updateBeat(index, {
                                                            target_words:
                                                                event.target
                                                                    .value ===
                                                                ""
                                                                    ? null
                                                                    : Number.parseInt(
                                                                          event
                                                                              .target
                                                                              .value,
                                                                          10,
                                                                      ),
                                                        })
                                                    }
                                                    className="w-16 rounded-lg border border-border/70 bg-background px-1.5 py-0.5 text-[11px]"
                                                />
                                                <span className="text-[10px] text-muted-foreground">
                                                    字
                                                </span>
                                                <Button
                                                    type="button"
                                                    variant="ghost"
                                                    size="icon"
                                                    className="h-6 w-6 rounded-full text-muted-foreground"
                                                    aria-label={`删除节拍 ${index + 1}`}
                                                    onClick={() =>
                                                        onBeatsChange(
                                                            beats.filter(
                                                                (_beat, current) =>
                                                                    current !==
                                                                    index,
                                                            ),
                                                        )
                                                    }
                                                >
                                                    <X className="h-3 w-3" />
                                                </Button>
                                            </div>
                                        </div>
                                    </li>
                                ))}
                            </ul>
                        )}
                    </div>
                </div>
            ) : null}
        </section>
    );
}

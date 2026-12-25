"use client";

import * as React from "react";
import { Clock, Layers, Loader2, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
    getBookBibleTimeline,
    updateBookEntity,
    type BibleTimelineResponse,
    type BookEntityRead,
} from "@/lib/api";

const NONFICTION_LANES = ["理论基础", "核心论证", "案例演进", "反例与边界"];
const FICTION_LANES = ["主线剧情", "人物弧光", "势力暗线", "历史前传"];

export interface BookBibleTimelineProps {
    bookId: number;
    bookType: string;
    entities: BookEntityRead[];
    onEntitiesChanged: () => void;
    onError?: (message: string) => void;
}

export function BookBibleTimeline({
    bookId,
    bookType,
    entities,
    onEntitiesChanged,
    onError,
}: BookBibleTimelineProps) {
    const [axis, setAxis] = React.useState<"chronological" | "chapter">(
        "chronological",
    );
    const [timeline, setTimeline] =
        React.useState<BibleTimelineResponse | null>(null);
    const [loading, setLoading] = React.useState(false);
    const [schedulingId, setSchedulingId] = React.useState<number | null>(null);

    const defaultLane =
        bookType === "fiction" ? FICTION_LANES[0] : NONFICTION_LANES[0];

    const reload = React.useCallback(async () => {
        setLoading(true);
        try {
            const data = await getBookBibleTimeline(bookId, { axis });
            setTimeline(data);
        } catch (err) {
            onError?.(err instanceof Error ? err.message : "加载时间线失败");
        } finally {
            setLoading(false);
        }
    }, [bookId, axis, onError]);

    React.useEffect(() => {
        void reload();
    }, [reload, entities.length]);

    const handleQuickSchedule = async (entityId: number) => {
        const entity = entities.find((e) => e.id === entityId);
        const maxOrder = (timeline?.lanes ?? [])
            .flatMap((l) => l.items)
            .reduce(
                (max, item) =>
                    typeof item.timeline_order === "number"
                        ? Math.max(max, item.timeline_order)
                        : max,
                0,
            );
        setSchedulingId(entityId);
        try {
            await updateBookEntity(bookId, entityId, {
                attributes: {
                    ...(entity?.attributes ?? {}),
                    timeline_order: maxOrder + 1,
                    timeline_lane:
                        (entity?.attributes?.timeline_lane as string) ||
                        defaultLane,
                },
            });
            onEntitiesChanged();
            await reload();
        } catch (err) {
            onError?.(err instanceof Error ? err.message : "排入时间线失败");
        } finally {
            setSchedulingId(null);
        }
    };

    return (
        <div className="space-y-3 text-xs">
            <div className="flex rounded-full border border-border/70 bg-background/60 p-0.5 text-[11px]">
                <button
                    type="button"
                    onClick={() => setAxis("chronological")}
                    className={cn(
                        "flex flex-1 items-center justify-center gap-1 rounded-full py-1 font-medium transition",
                        axis === "chronological"
                            ? "bg-primary text-primary-foreground"
                            : "text-muted-foreground hover:text-foreground",
                    )}
                >
                    <Clock className="h-3 w-3" />
                    按时间序
                </button>
                <button
                    type="button"
                    onClick={() => setAxis("chapter")}
                    className={cn(
                        "flex flex-1 items-center justify-center gap-1 rounded-full py-1 font-medium transition",
                        axis === "chapter"
                            ? "bg-primary text-primary-foreground"
                            : "text-muted-foreground hover:text-foreground",
                    )}
                >
                    <Layers className="h-3 w-3" />
                    按章节脉络
                </button>
            </div>

            {loading && !timeline ? (
                <div className="flex items-center justify-center py-8 text-muted-foreground">
                    <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />
                    正在加载时间线…
                </div>
            ) : !timeline ? null : (
                <>
                    {timeline.lanes.length === 0 ? (
                        <p className="rounded-xl border border-dashed border-border/70 p-4 text-center text-muted-foreground">
                            当前轴向下暂无已排期卡片，可从下方未排期列表中一键加入。
                        </p>
                    ) : (
                        <div className="space-y-3">
                            {timeline.lanes.map((lane) => (
                                <section
                                    key={`${lane.chapter_id ?? lane.lane}`}
                                    className="rounded-xl border border-border/70 bg-background/70 p-3"
                                >
                                    <h4 className="mb-2 text-[11px] font-semibold text-foreground">
                                        {lane.lane}
                                    </h4>
                                    {lane.items.length === 0 ? (
                                        <p className="text-[11px] text-muted-foreground">
                                            （本章暂未绑定实体）
                                        </p>
                                    ) : (
                                        <ol className="space-y-2 border-l-2 border-primary/30 pl-3">
                                            {lane.items.map((item) => (
                                                <li
                                                    key={item.id}
                                                    className="rounded-lg border border-border/60 bg-card p-2"
                                                >
                                                    <div className="flex items-center justify-between gap-2">
                                                        <span className="font-medium text-foreground">
                                                            {item.name}
                                                        </span>
                                                        {item.timeline_label && (
                                                            <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[10px] text-primary">
                                                                {
                                                                    item.timeline_label
                                                                }
                                                            </span>
                                                        )}
                                                    </div>
                                                    {item.summary && (
                                                        <p className="mt-1 line-clamp-2 text-[11px] text-muted-foreground">
                                                            {item.summary}
                                                        </p>
                                                    )}
                                                </li>
                                            ))}
                                        </ol>
                                    )}
                                </section>
                            ))}
                        </div>
                    )}

                    {timeline.unscheduled_count > 0 && (
                        <div className="rounded-xl border border-border/70 bg-muted/30 p-3">
                            <p className="mb-2 text-[11px] font-semibold text-muted-foreground">
                                未排期实体 ({timeline.unscheduled_count})
                            </p>
                            <div className="space-y-1.5">
                                {timeline.unscheduled_entities.map((ent) => (
                                    <div
                                        key={ent.id}
                                        className="flex items-center justify-between gap-2 rounded-lg border border-border/60 bg-card px-2.5 py-1.5"
                                    >
                                        <span className="truncate text-foreground">
                                            {ent.name}
                                        </span>
                                        {axis === "chronological" && (
                                            <Button
                                                type="button"
                                                size="sm"
                                                variant="outline"
                                                className="h-6 gap-1 px-2 text-[10px]"
                                                disabled={
                                                    schedulingId === ent.id
                                                }
                                                onClick={() =>
                                                    void handleQuickSchedule(
                                                        ent.id,
                                                    )
                                                }
                                            >
                                                <Plus className="h-2.5 w-2.5" />
                                                加入时间线
                                            </Button>
                                        )}
                                    </div>
                                ))}
                            </div>
                        </div>
                    )}
                </>
            )}
        </div>
    );
}

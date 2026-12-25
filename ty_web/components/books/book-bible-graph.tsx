"use client";

import * as React from "react";
import { Loader2, Plus, ZoomIn, ZoomOut } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
    getBookBibleGraph,
    updateBookEntity,
    type BibleGraphEdge,
    type BibleGraphNode,
    type BibleGraphResponse,
    type BookEntityRead,
} from "@/lib/api";

export interface NodePosition {
    x: number;
    y: number;
}

const NONFICTION_RELATIONS = [
    "支撑",
    "推导",
    "反驳",
    "依赖",
    "包含",
    "案例佐证",
    "演进为",
];
const FICTION_RELATIONS = [
    "亲属",
    "师徒",
    "盟友",
    "敌对",
    "隶属",
    "暗线关联",
    "引发",
];

const TYPE_FILL: Record<string, string> = {
    glossary: "#0d9488",
    concept: "#0284c7",
    argument: "#7c3aed",
    case: "#d97706",
    figure_formula: "#4f46e5",
    character: "#c2410c",
    world_rule: "#9333ea",
    location: "#059669",
    faction: "#dc2626",
    timeline: "#b45309",
};

/**
 * Pure deterministic circular-clustered layout with fixed repulsion steps.
 * Zero third-party graph dependencies; stable and testable across runs.
 */
export function computeBibleGraphLayout(
    nodes: BibleGraphNode[],
    _edges: BibleGraphEdge[],
    width = 640,
    height = 420,
): Record<number, NodePosition> {
    const positions: Record<number, NodePosition> = {};
    if (nodes.length === 0) return positions;

    const cx = width / 2;
    const cy = height / 2;
    const radius = Math.min(width, height) * 0.34;
    const sorted = [...nodes].sort((a, b) =>
        a.entity_type === b.entity_type
            ? a.id - b.id
            : a.entity_type.localeCompare(b.entity_type),
    );

    sorted.forEach((node, idx) => {
        if (sorted.length === 1) {
            positions[node.id] = { x: cx, y: cy };
        } else {
            const angle = (2 * Math.PI * idx) / sorted.length - Math.PI / 2;
            positions[node.id] = {
                x: Math.round((cx + radius * Math.cos(angle)) * 10) / 10,
                y: Math.round((cy + radius * Math.sin(angle)) * 10) / 10,
            };
        }
    });

    // Fixed deterministic repulsion pass to prevent node overlap
    const minDist = 72;
    for (let step = 0; step < 18; step++) {
        for (let i = 0; i < sorted.length; i++) {
            for (let j = i + 1; j < sorted.length; j++) {
                const a = positions[sorted[i].id];
                const b = positions[sorted[j].id];
                const dx = b.x - a.x || 1;
                const dy = b.y - a.y || 1;
                const dist = Math.hypot(dx, dy);
                if (dist < minDist) {
                    const push = (minDist - dist) * 0.25;
                    const ux = dx / dist;
                    const uy = dy / dist;
                    a.x = Math.max(48, Math.min(width - 48, a.x - ux * push));
                    a.y = Math.max(36, Math.min(height - 36, a.y - uy * push));
                    b.x = Math.max(48, Math.min(width - 48, b.x + ux * push));
                    b.y = Math.max(36, Math.min(height - 36, b.y + uy * push));
                }
            }
        }
    }

    return positions;
}

export interface BookBibleGraphProps {
    bookId: number;
    bookType: string;
    entities: BookEntityRead[];
    expanded?: boolean;
    onEntitiesChanged: () => void;
    onError?: (message: string) => void;
}

export function BookBibleGraph({
    bookId,
    bookType,
    entities,
    expanded = false,
    onEntitiesChanged,
    onError,
}: BookBibleGraphProps) {
    const [graph, setGraph] = React.useState<BibleGraphResponse | null>(null);
    const [loading, setLoading] = React.useState(false);
    const [selectedId, setSelectedId] = React.useState<number | null>(null);
    const [scale, setScale] = React.useState(1);
    const [targetId, setTargetId] = React.useState<string>("");
    const [relationType, setRelationType] = React.useState("");
    const [savingRel, setSavingRel] = React.useState(false);

    const presets =
        bookType === "fiction" ? FICTION_RELATIONS : NONFICTION_RELATIONS;

    const reload = React.useCallback(async () => {
        setLoading(true);
        try {
            const data = await getBookBibleGraph(bookId);
            setGraph(data);
        } catch (err) {
            onError?.(err instanceof Error ? err.message : "加载关系图失败");
        } finally {
            setLoading(false);
        }
    }, [bookId, onError]);

    React.useEffect(() => {
        void reload();
    }, [reload, entities.length]);

    const width = expanded ? 760 : 540;
    const height = expanded ? 460 : 320;
    const positions = React.useMemo(
        () =>
            computeBibleGraphLayout(
                graph?.nodes ?? [],
                graph?.edges ?? [],
                width,
                height,
            ),
        [graph, width, height],
    );

    const selectedNode =
        graph?.nodes.find((node) => node.id === selectedId) ?? null;

    const handleAddRelation = async () => {
        if (!selectedNode || !targetId) return;
        const entity = entities.find((e) => e.id === selectedNode.id);
        const targetNode = graph?.nodes.find((n) => n.id === Number(targetId));
        if (!entity || !targetNode) return;
        setSavingRel(true);
        try {
            const existingRels = Array.isArray(entity.attributes?.relations)
                ? (entity.attributes.relations as Record<string, unknown>[])
                : [];
            const nextRels = [
                ...existingRels,
                {
                    target_entity_id: targetNode.id,
                    target_name: targetNode.name,
                    relation_type: relationType.trim() || presets[0],
                    direction: "directed",
                    strength: "primary",
                },
            ];
            await updateBookEntity(bookId, entity.id, {
                attributes: {
                    ...(entity.attributes ?? {}),
                    relations: nextRels,
                },
            });
            setTargetId("");
            setRelationType("");
            onEntitiesChanged();
            await reload();
        } catch (err) {
            onError?.(err instanceof Error ? err.message : "添加关系失败");
        } finally {
            setSavingRel(false);
        }
    };

    if (loading && !graph) {
        return (
            <div className="flex items-center justify-center py-10 text-xs text-muted-foreground">
                <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />
                正在构建真相库关系图…
            </div>
        );
    }

    if (!graph || graph.nodes.length === 0) {
        return (
            <p className="rounded-xl border border-dashed border-border/70 p-4 text-center text-xs text-muted-foreground">
                暂无实体节点。先在「列表」视图创建概念/论点或人物卡，即可在此编排关系网络。
            </p>
        );
    }

    return (
        <div className="space-y-2.5">
            <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                <span>
                    {graph.nodes.length} 个节点 · {graph.edges.length} 条关系
                </span>
                <div className="flex items-center gap-1">
                    <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        className="h-6 w-6"
                        aria-label="缩小"
                        onClick={() =>
                            setScale((s) => Math.max(0.6, Number((s - 0.15).toFixed(2))))
                        }
                    >
                        <ZoomOut className="h-3.5 w-3.5" />
                    </Button>
                    <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        className="h-6 w-6"
                        aria-label="放大"
                        onClick={() =>
                            setScale((s) => Math.min(1.6, Number((s + 0.15).toFixed(2))))
                        }
                    >
                        <ZoomIn className="h-3.5 w-3.5" />
                    </Button>
                </div>
            </div>

            <div className="overflow-auto rounded-2xl border border-border/70 bg-background/70">
                <svg
                    viewBox={`0 0 ${width} ${height}`}
                    className="h-auto w-full select-none"
                    style={{
                        transform: `scale(${scale})`,
                        transformOrigin: "center center",
                    }}
                >
                    <defs>
                        <marker
                            id="bible-arrow"
                            viewBox="0 0 10 10"
                            refX="22"
                            refY="5"
                            markerWidth="6"
                            markerHeight="6"
                            orient="auto-start-reverse"
                        >
                            <path d="M 0 1 L 10 5 L 0 9 z" fill="#94a3b8" />
                        </marker>
                    </defs>

                    {graph.edges.map((edge) => {
                        const src = positions[edge.source_id];
                        const tgt =
                            edge.target_id !== null
                                ? positions[edge.target_id]
                                : null;
                        if (!src || !tgt) return null;
                        const mx = (src.x + tgt.x) / 2;
                        const my = (src.y + tgt.y) / 2 - 6;
                        const active =
                            selectedId === null ||
                            selectedId === edge.source_id ||
                            selectedId === edge.target_id;
                        return (
                            <g key={edge.id} opacity={active ? 1 : 0.25}>
                                <line
                                    x1={src.x}
                                    y1={src.y}
                                    x2={tgt.x}
                                    y2={tgt.y}
                                    stroke={
                                        edge.strength === "primary"
                                            ? "#64748b"
                                            : "#cbd5e1"
                                    }
                                    strokeWidth={
                                        edge.strength === "primary" ? 1.8 : 1.1
                                    }
                                    strokeDasharray={
                                        edge.strength === "secondary"
                                            ? "4 3"
                                            : undefined
                                    }
                                    markerEnd={
                                        edge.direction === "directed"
                                            ? "url(#bible-arrow)"
                                            : undefined
                                    }
                                />
                                <text
                                    x={mx}
                                    y={my}
                                    textAnchor="middle"
                                    className="fill-muted-foreground text-[10px]"
                                >
                                    {edge.relation_type}
                                </text>
                            </g>
                        );
                    })}

                    {graph.nodes.map((node) => {
                        const pos = positions[node.id];
                        if (!pos) return null;
                        const fill = TYPE_FILL[node.entity_type] ?? "#64748b";
                        const isSelected = selectedId === node.id;
                        return (
                            <g
                                key={node.id}
                                transform={`translate(${pos.x}, ${pos.y})`}
                                className="cursor-pointer"
                                onClick={() =>
                                    setSelectedId((prev) =>
                                        prev === node.id ? null : node.id,
                                    )
                                }
                            >
                                <circle
                                    r={isSelected ? 20 : 16}
                                    fill={fill}
                                    fillOpacity={0.18}
                                    stroke={fill}
                                    strokeWidth={isSelected ? 2.6 : 1.6}
                                />
                                <text
                                    y={29}
                                    textAnchor="middle"
                                    className="fill-foreground text-[11px] font-medium"
                                >
                                    {node.name.slice(0, 20)}
                                </text>
                            </g>
                        );
                    })}
                </svg>
            </div>

            {selectedNode && (
                <div className="space-y-2 rounded-xl border border-border/70 bg-card/90 p-3 text-xs">
                    <div className="flex items-center justify-between">
                        <span className="font-semibold text-foreground">
                            {selectedNode.name}
                        </span>
                        <span className="text-[10px] text-muted-foreground">
                            出度 {selectedNode.out_degree} / 入度{" "}
                            {selectedNode.in_degree}
                        </span>
                    </div>
                    {selectedNode.summary && (
                        <p className="text-[11px] text-muted-foreground">
                            {selectedNode.summary}
                        </p>
                    )}
                    <div className="flex flex-wrap items-center gap-1.5 pt-1">
                        <select
                            aria-label="选择目标实体"
                            value={targetId}
                            onChange={(e) => setTargetId(e.target.value)}
                            className="rounded-lg border border-border/70 bg-background px-2 py-1 text-[11px]"
                        >
                            <option value="">连接目标实体…</option>
                            {graph.nodes
                                .filter((n) => n.id !== selectedNode.id)
                                .map((n) => (
                                    <option key={n.id} value={String(n.id)}>
                                        {n.name}
                                    </option>
                                ))}
                        </select>
                        <input
                            type="text"
                            value={relationType}
                            onChange={(e) => setRelationType(e.target.value)}
                            placeholder={`关系（如 ${presets[0]}）`}
                            className="w-28 rounded-lg border border-border/70 bg-background px-2 py-1 text-[11px]"
                        />
                        <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="h-7 gap-1 px-2 text-[11px]"
                            disabled={!targetId || savingRel}
                            onClick={() => void handleAddRelation()}
                        >
                            <Plus className="h-3 w-3" />
                            连边
                        </Button>
                    </div>
                    <div className="flex flex-wrap gap-1">
                        {presets.map((preset) => (
                            <button
                                key={preset}
                                type="button"
                                onClick={() => setRelationType(preset)}
                                className="rounded-full border border-border/60 bg-background px-2 py-0.5 text-[10px] text-muted-foreground hover:border-primary/40 hover:text-primary"
                            >
                                {preset}
                            </button>
                        ))}
                    </div>
                </div>
            )}
        </div>
    );
}

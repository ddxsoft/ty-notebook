import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
    BookBibleGraph,
    computeBibleGraphLayout,
} from "@/components/books/book-bible-graph";
import { BookBibleTimeline } from "@/components/books/book-bible-timeline";
import type { BibleGraphResponse, BibleTimelineResponse } from "@/lib/api";

const mockGetBookBibleGraph = vi.fn();
const mockGetBookBibleTimeline = vi.fn();
const mockUpdateBookEntity = vi.fn();

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
    return {
        ...actual,
        getBookBibleGraph: (...args: unknown[]) =>
            mockGetBookBibleGraph(...args),
        getBookBibleTimeline: (...args: unknown[]) =>
            mockGetBookBibleTimeline(...args),
        updateBookEntity: (...args: unknown[]) => mockUpdateBookEntity(...args),
    };
});

const SAMPLE_GRAPH: BibleGraphResponse = {
    nodes: [
        {
            id: 1,
            entity_type: "concept",
            name: "Action Principle",
            aliases: [],
            summary: "Least action",
            chapter_ids: [10],
            chapter_count: 1,
            in_degree: 0,
            out_degree: 1,
            is_always_inject: true,
            timeline_order: 1,
            timeline_label: "1744",
            timeline_lane: "理论基础",
        },
        {
            id: 2,
            entity_type: "concept",
            name: "Euler-Lagrange",
            aliases: [],
            summary: "Equations of motion",
            chapter_ids: [10],
            chapter_count: 1,
            in_degree: 1,
            out_degree: 0,
            is_always_inject: false,
            timeline_order: 2,
            timeline_label: "1755",
            timeline_lane: "理论基础",
        },
    ],
    edges: [
        {
            id: "e-1-2-0",
            source_id: 1,
            target_id: 2,
            target_name: "Euler-Lagrange",
            is_unresolved_target: false,
            relation_type: "推导",
            direction: "directed",
            strength: "primary",
            note: "Variational calculus",
            chapter_id: 10,
        },
    ],
    stats: { node_count: 2, edge_count: 1, unresolved_edge_count: 0 },
};

const SAMPLE_TIMELINE: BibleTimelineResponse = {
    axis: "chronological",
    lanes: [
        {
            lane: "理论基础",
            chapter_id: null,
            chapter_title: null,
            items: [
                {
                    id: 1,
                    entity_type: "concept",
                    name: "Action Principle",
                    summary: "Least action",
                    timeline_order: 1,
                    timeline_label: "1744",
                    timeline_lane: "理论基础",
                    chapter_ids: [10],
                },
            ],
        },
    ],
    unscheduled_count: 1,
    unscheduled_entities: [
        {
            id: 2,
            entity_type: "concept",
            name: "Euler-Lagrange",
            summary: "Equations of motion",
            timeline_order: null,
            timeline_label: null,
            timeline_lane: null,
            chapter_ids: [10],
        },
    ],
};

describe("Task 3.2: Native SVG Bible Graph and Dual-Axis Timeline", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        mockGetBookBibleGraph.mockResolvedValue(SAMPLE_GRAPH);
        mockGetBookBibleTimeline.mockResolvedValue(SAMPLE_TIMELINE);
        mockUpdateBookEntity.mockResolvedValue({});
    });

    it("computes deterministic non-overlapping SVG layout and renders relation edges", async () => {
        const layoutA = computeBibleGraphLayout(
            SAMPLE_GRAPH.nodes,
            SAMPLE_GRAPH.edges,
        );
        const layoutB = computeBibleGraphLayout(
            SAMPLE_GRAPH.nodes,
            SAMPLE_GRAPH.edges,
        );
        expect(layoutA).toEqual(layoutB);
        expect(Number.isFinite(layoutA[1].x)).toBe(true);
        expect(layoutA[1].x !== layoutA[2].x || layoutA[1].y !== layoutA[2].y).toBe(
            true,
        );

        render(
            <BookBibleGraph
                bookId={1}
                bookType="academic"
                entities={[]}
                onEntitiesChanged={vi.fn()}
            />,
        );

        await waitFor(() => {
            expect(screen.getByText("Action Principle")).toBeInTheDocument();
        });
        expect(screen.getByText("Euler-Lagrange")).toBeInTheDocument();
        expect(screen.getByText("推导")).toBeInTheDocument();
    });

    it("switches between chronological swimlanes and chapter axis and schedules unplaced entities", async () => {
        render(
            <BookBibleTimeline
                bookId={1}
                bookType="academic"
                entities={[
                    {
                        id: 2,
                        book_id: 1,
                        entity_type: "concept",
                        name: "Euler-Lagrange",
                        aliases: [],
                        summary: "Equations of motion",
                        attributes: {},
                        chapter_ids: [10],
                        is_always_inject: false,
                        sort_order: 0,
                        source_refs: [],
                    },
                ]}
                onEntitiesChanged={vi.fn()}
            />,
        );

        await waitFor(() => {
            expect(screen.getByText("理论基础")).toBeInTheDocument();
        });
        expect(screen.getByText("未排期实体 (1)")).toBeInTheDocument();

        // Schedule unplaced entity
        fireEvent.click(screen.getByRole("button", { name: "加入时间线" }));
        await waitFor(() => {
            expect(mockUpdateBookEntity).toHaveBeenCalledWith(
                1,
                2,
                expect.objectContaining({
                    attributes: expect.objectContaining({
                        timeline_order: 2,
                    }),
                }),
            );
        });

        // Switch axis to chapter
        fireEvent.click(screen.getByRole("button", { name: "按章节脉络" }));
        await waitFor(() => {
            expect(mockGetBookBibleTimeline).toHaveBeenLastCalledWith(
                1,
                expect.objectContaining({ axis: "chapter" }),
            );
        });
    });
});

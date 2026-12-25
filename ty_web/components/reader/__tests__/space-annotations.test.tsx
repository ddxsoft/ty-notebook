import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SpaceAnnotationsPanel } from "@/components/reader/space-annotations-panel";
import { ImportAnnotationsModal } from "@/components/books/import-annotations-modal";
import type { ReaderAnnotationRead } from "@/lib/api";

const mockGetSpaceAnnotations = vi.fn();
const mockCreateBookSource = vi.fn();
const mockDeleteReaderAnnotation = vi.fn();

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
    return {
        ...actual,
        getSpaceAnnotations: (...args: unknown[]) =>
            mockGetSpaceAnnotations(...args),
        createBookSource: (...args: unknown[]) => mockCreateBookSource(...args),
        deleteReaderAnnotation: (...args: unknown[]) =>
            mockDeleteReaderAnnotation(...args),
    };
});

const ANNOTATIONS: ReaderAnnotationRead[] = [
    {
        id: 701,
        search_space_id: 5,
        reader_item_id: 12,
        chapter_id: 34,
        block_id: 56,
        target_side: "source",
        target_lang: null,
        translation_style: null,
        quote_text: "Noether's theorem links symmetries to conservation laws.",
        content_hash: "h-701",
        start_offset: 0,
        end_offset: 17,
        color: "emerald",
        kind: "evidence",
        note_text: "第三章核心论据",
        tags: ["对称性"],
        is_orphaned: false,
        item_title: "Classical Field Theory",
        chapter_title: "Ch.2 Symmetries",
    },
    {
        id: 702,
        search_space_id: 5,
        reader_item_id: 13,
        chapter_id: 40,
        block_id: 60,
        target_side: "source",
        target_lang: null,
        translation_style: null,
        quote_text: "The iron gate stood silent in the mist.",
        content_hash: "h-702",
        start_offset: null,
        end_offset: null,
        color: "violet",
        kind: "foreshadow",
        note_text: "尾声伏笔",
        tags: ["意象"],
        is_orphaned: false,
        item_title: "Chronicle of Mist",
        chapter_title: "Prologue",
    },
];

describe("Task 1.4: Space-wide annotation cards & writing studio importer", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        mockGetSpaceAnnotations.mockResolvedValue({
            items: ANNOTATIONS,
            total: ANNOTATIONS.length,
        });
        mockCreateBookSource.mockResolvedValue({ id: 901 });
    });

    it("loads cross-book annotations with jump links containing chapter/block/annotation params", async () => {
        render(<SpaceAnnotationsPanel searchSpaceId={5} />);

        await waitFor(() => {
            expect(screen.getByText("第三章核心论据")).toBeInTheDocument();
        });
        expect(screen.getByText("尾声伏笔")).toBeInTheDocument();

        const jumpLink = screen.getByRole("link", {
            name: /Classical Field Theory/,
        });
        expect(jumpLink.getAttribute("href")).toBe(
            "/reader/12?chapter=34&block=56&annotation=701",
        );

        // Filter by kind
        fireEvent.change(screen.getByLabelText("按分类筛选"), {
            target: { value: "evidence" },
        });
        await waitFor(() => {
            expect(mockGetSpaceAnnotations).toHaveBeenLastCalledWith(
                5,
                expect.objectContaining({ kind: "evidence" }),
            );
        });
    });

    it("batch-imports selected reader annotations into a book as reader_annotation sources", async () => {
        const onImported = vi.fn();
        render(
            <ImportAnnotationsModal
                open={true}
                searchSpaceId={5}
                bookId={99}
                chapterId={10}
                onClose={vi.fn()}
                onImported={onImported}
            />,
        );

        await waitFor(() => {
            expect(screen.getByText("第三章核心论据")).toBeInTheDocument();
        });

        const checkboxes = screen.getAllByRole("checkbox");
        fireEvent.click(checkboxes[0]);
        fireEvent.click(checkboxes[1]);

        fireEvent.click(screen.getByRole("button", { name: /导入已选/ }));

        await waitFor(() => {
            expect(mockCreateBookSource).toHaveBeenCalledTimes(2);
        });
        expect(mockCreateBookSource).toHaveBeenCalledWith(
            99,
            expect.objectContaining({
                chapter_id: 10,
                source_type: "reader_annotation",
                source_ref_id: "701",
                citation_key: "ra-701",
            }),
        );
        expect(onImported).toHaveBeenCalledTimes(1);
    });
});

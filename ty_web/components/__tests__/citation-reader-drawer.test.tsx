import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MarkdownViewer } from "@/components/markdown-viewer";
import { CitationDrawer } from "@/components/citation-drawer";
import type { ReaderCitationResolved } from "@/lib/api";

const mockResolveReaderCitation = vi.fn();

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
    return {
        ...actual,
        resolveReaderCitation: (...args: unknown[]) =>
            mockResolveReaderCitation(...args),
    };
});

const RESOLVED_READER: ReaderCitationResolved = {
    reader_item_id: 7,
    item_title: "Variational Mechanics",
    item_author: "Lanczos",
    source_type: "upload",
    format: "epub",
    chapter_id: 12,
    chapter_title: "Ch.1 Action",
    block_id: 108,
    order_index: 3,
    source_text: "Hamilton's principle states that the action is stationary.",
    translation: {
        translated_text: "哈密顿原理指出作用量取驻值。",
        target_lang: "zh-CN",
        style: "standard",
        provider: "openai_compatible",
        model_name: "test",
        is_user_edited: true,
    },
    neighbors: [],
    annotations: [
        {
            id: 42,
            search_space_id: 3,
            reader_item_id: 7,
            chapter_id: 12,
            block_id: 108,
            target_side: "source",
            target_lang: null,
            translation_style: null,
            quote_text: "Hamilton's principle",
            content_hash: "h-108",
            start_offset: 0,
            end_offset: 20,
            color: "amber",
            kind: "evidence",
            note_text: "核心物理公理",
            tags: ["力学"],
            is_orphaned: false,
        },
    ],
    locator: { reader_item_id: 7, chapter_id: 12, block_id: 108 },
    is_orphaned: false,
};

describe("Task 2.3: MarkdownViewer and CitationDrawer reader & durable keys", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        mockResolveReaderCitation.mockResolvedValue(RESOLVED_READER);
    });

    it("linkifies numeric, zk-N, rd-N, ra-N, and durable zk-8hex citation handles", () => {
        const onClick = vi.fn();
        render(
            <MarkdownViewer
                content="Refs: [citation:12] [citation:zk-1] [citation:rd-1] [citation:ra-42] [citation:zk-a1b2c3d4]."
                onCitationClick={onClick}
            />,
        );

        for (const label of ["#12", "zk-1", "rd-1", "ra-42", "zk-a1b2c3d4"]) {
            fireEvent.click(screen.getByRole("button", { name: label }));
        }

        expect(onClick.mock.calls.map((c) => c[0])).toEqual([
            "12",
            "zk-1",
            "rd-1",
            "ra-42",
            "zk-a1b2c3d4",
        ]);
    });

    it("resolves rd-1 in CitationDrawer with reader deep link and SendToBook action", async () => {
        const onSaveToBook = vi.fn();
        render(
            <CitationDrawer
                citationId="rd-1"
                searchSpaceId={3}
                citation={{
                    source: "reader_block",
                    chunk_id: "rb:108",
                    document_id: "7",
                    title: "Variational Mechanics",
                    locator: {
                        reader_item_id: 7,
                        chapter_id: 12,
                        block_id: 108,
                        annotation_id: 42,
                    } as never,
                }}
                onClose={vi.fn()}
                onSaveToBook={onSaveToBook}
            />,
        );

        await waitFor(() => {
            expect(
                screen.getByText(
                    "Hamilton's principle states that the action is stationary.",
                ),
            ).toBeInTheDocument();
        });
        expect(
            screen.getByText("哈密顿原理指出作用量取驻值。"),
        ).toBeInTheDocument();
        expect(screen.getByText("核心物理公理")).toBeInTheDocument();

        const readerLink = screen.getByRole("link", { name: /在阅读器中定位/ });
        expect(readerLink.getAttribute("href")).toBe(
            "/reader/7?chapter=12&block=108&annotation=42",
        );

        fireEvent.click(screen.getByRole("button", { name: /收入书稿素材/ }));
        expect(onSaveToBook).toHaveBeenCalledTimes(1);
    });
});

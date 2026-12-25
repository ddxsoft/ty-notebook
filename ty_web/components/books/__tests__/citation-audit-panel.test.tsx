import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CitationAuditPanel } from "@/components/books/citation-audit-panel";
import type { BookCitationAuditResponse } from "@/lib/api";

const mockGetBookCitationAudit = vi.fn();
const mockUpdateBookSource = vi.fn();

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
    return {
        ...actual,
        getBookCitationAudit: (...args: unknown[]) =>
            mockGetBookCitationAudit(...args),
        updateBookSource: (...args: unknown[]) => mockUpdateBookSource(...args),
    };
});

const AUDIT_DATA: BookCitationAuditResponse = {
    summary: {
        total_citations: 4,
        unique_resolved_keys: 2,
        unresolved_count: 1,
        unused_sources_count: 1,
        missing_locator_count: 1,
    },
    unresolved_handles: [
        {
            key: "zk-99",
            chapter_id: 12,
            chapter_key: "ch-01",
            chapter_title: "第一章",
            line_number: 5,
            snippet: "根据 [citation:zk-99] 可知",
        },
    ],
    unused_sources: [
        {
            source_id: 88,
            chapter_id: 12,
            citation_key: "ra-88",
            title: "力学批注",
            source_type: "reader_annotation",
            usage_role: "evidence",
        },
    ],
    missing_locator_citations: [
        {
            key: "man-1",
            source_id: 90,
            title: "手工摘录",
            source_type: "manual_snippet",
            chapter_ids: [12],
        },
    ],
    chapter_coverage: [],
    source_distribution: { reader_annotation: 1, manual_snippet: 1 },
};

describe("Task 3.3: CitationAuditPanel", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        mockGetBookCitationAudit.mockResolvedValue(AUDIT_DATA);
        mockUpdateBookSource.mockResolvedValue({ id: 90 });
    });

    it("jumps to unresolved citation, inserts unused source handle, and fixes missing locator", async () => {
        const onJump = vi.fn();
        const onInsert = vi.fn();

        render(
            <CitationAuditPanel
                bookId={1}
                onJumpToChapterLine={onJump}
                onInsertCitationKey={onInsert}
            />,
        );

        await waitFor(() => {
            expect(screen.getByText("zk-99")).toBeInTheDocument();
        });

        fireEvent.click(screen.getByRole("button", { name: /跳转修复/ }));
        expect(onJump).toHaveBeenCalledWith(12, 5);

        fireEvent.click(screen.getByRole("button", { name: /插入引用/ }));
        expect(onInsert).toHaveBeenCalledWith("ra-88");

        fireEvent.click(screen.getByRole("button", { name: /补填定位/ }));
        fireEvent.change(screen.getByPlaceholderText("页码（如 12）"), {
            target: { value: "42" },
        });
        fireEvent.click(screen.getByRole("button", { name: "保存定位" }));

        await waitFor(() => {
            expect(mockUpdateBookSource).toHaveBeenCalledWith(
                1,
                90,
                expect.objectContaining({
                    locator: expect.objectContaining({ page_start: 42 }),
                }),
            );
        });
    });
});

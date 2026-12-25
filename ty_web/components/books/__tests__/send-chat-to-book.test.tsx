import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SendChatToBookModal } from "@/components/books/send-chat-to-book-modal";

const mockGetBooks = vi.fn();
const mockGetBookChapters = vi.fn();
const mockGetWritingStatus = vi.fn();
const mockImportChatToBookSources = vi.fn();
const mockCreateChapterDraftFromChat = vi.fn();
const mockPreviewBookFromResearch = vi.fn();
const mockApplyBookFromResearch = vi.fn();

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
    return {
        ...actual,
        getBooks: (...args: unknown[]) => mockGetBooks(...args),
        getBookChapters: (...args: unknown[]) => mockGetBookChapters(...args),
        getWritingStatus: (...args: unknown[]) => mockGetWritingStatus(...args),
        importChatToBookSources: (...args: unknown[]) =>
            mockImportChatToBookSources(...args),
        createChapterDraftFromChat: (...args: unknown[]) =>
            mockCreateChapterDraftFromChat(...args),
        previewBookFromResearch: (...args: unknown[]) =>
            mockPreviewBookFromResearch(...args),
        applyBookFromResearch: (...args: unknown[]) =>
            mockApplyBookFromResearch(...args),
    };
});

describe("Task 2.4: SendChatToBookModal three-path conversion", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        mockGetBooks.mockResolvedValue({
            items: [
                {
                    id: 11,
                    search_space_id: 3,
                    title: "Mechanics Monograph",
                    book_type: "academic",
                    status: "drafting",
                },
            ],
            total: 1,
        });
        mockGetBookChapters.mockResolvedValue([]);
        mockGetWritingStatus.mockResolvedValue({
            enabled: true,
            ai_enabled: true,
            export_enabled: true,
        });
        mockImportChatToBookSources.mockResolvedValue([{ id: 1 }]);
        mockCreateChapterDraftFromChat.mockResolvedValue({
            chapter: { id: 88, title: "Draft Ch" },
            sources: [],
        });
        mockPreviewBookFromResearch.mockResolvedValue({
            title: "Research Outline",
            book_type: "academic",
            description: "Synthesized",
            chapters: [
                {
                    chapter_key: "p-1",
                    parent_key: null,
                    node_kind: "part",
                    level: 1,
                    title: "Part I Variational",
                    outline_brief: "Intro",
                    beat_sheet: [],
                    citation_keys: [],
                },
            ],
        });
        mockApplyBookFromResearch.mockResolvedValue({
            mode: "append",
            book_id: 11,
            proposal_id: 77,
            created_chapter_ids: [],
        });
    });

    it("submits chat synthesis as book sources and as a new draft chapter", async () => {
        render(
            <SendChatToBookModal
                open={true}
                searchSpaceId={3}
                messageId="msg-1"
                content="Hamilton principle conclusion [citation:rd-1]."
                citations={{
                    "rd-1": {
                        source: "reader_block",
                        chunk_id: "rb:10",
                        document_id: "7",
                        title: "Mechanics Primer",
                    },
                }}
                onClose={vi.fn()}
            />,
        );

        await waitFor(() => {
            expect(mockGetBooks).toHaveBeenCalledWith(3);
        });

        // Tab 1: save as source
        fireEvent.click(screen.getByRole("button", { name: "保存为素材" }));
        await waitFor(() => {
            expect(mockImportChatToBookSources).toHaveBeenCalledWith(
                11,
                expect.objectContaining({
                    include_citations: true,
                }),
            );
        });

        // Tab 2: create new draft chapter
        fireEvent.click(screen.getByRole("button", { name: "生成新章节草稿" }));
        fireEvent.click(screen.getByRole("button", { name: "创建章节草稿" }));
        await waitFor(() => {
            expect(mockCreateChapterDraftFromChat).toHaveBeenCalledWith(
                11,
                expect.objectContaining({
                    content_md: "Hamilton principle conclusion [citation:rd-1].",
                }),
            );
        });
    });

    it("runs two-step AI outline preview and submits append proposal without mutating existing book", async () => {
        render(
            <SendChatToBookModal
                open={true}
                searchSpaceId={3}
                messageId="msg-2"
                content="Deep research synthesis"
                citations={{}}
                onClose={vi.fn()}
            />,
        );

        await waitFor(() => {
            expect(mockGetBooks).toHaveBeenCalledWith(3);
        });

        fireEvent.click(screen.getByRole("button", { name: "AI 提炼大纲" }));
        fireEvent.click(screen.getByRole("button", { name: "生成大纲预览" }));

        await waitFor(() => {
            expect(screen.getByDisplayValue("Part I Variational")).toBeInTheDocument();
        });

        // Switch target mode to append to existing book
        fireEvent.click(screen.getByLabelText("追加到已有书（提交待审提案）"));
        fireEvent.click(screen.getByRole("button", { name: "提交追加提案" }));

        await waitFor(() => {
            expect(mockApplyBookFromResearch).toHaveBeenCalledWith(
                expect.objectContaining({
                    mode: "append",
                    target_book_id: 11,
                }),
            );
        });
    });
});

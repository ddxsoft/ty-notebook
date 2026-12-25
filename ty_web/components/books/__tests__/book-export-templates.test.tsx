import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

const createBookJobMock = vi.fn();
const getBookJobsMock = vi.fn();
const updateBookMock = vi.fn();
const downloadBookExportMock = vi.fn();
const publishBookToReaderMock = vi.fn();

vi.mock("@/lib/api", () => ({
    createBookJob: (...args: unknown[]) => createBookJobMock(...args),
    getBookJobs: (...args: unknown[]) => getBookJobsMock(...args),
    updateBook: (...args: unknown[]) => updateBookMock(...args),
    downloadBookExport: (...args: unknown[]) => downloadBookExportMock(...args),
    publishBookToReader: (...args: unknown[]) => publishBookToReaderMock(...args),
}));

import { BookExportPanel } from "@/components/books/book-export-panel";

describe("BookExportPanel dual-mode templates & preset persistence", () => {
    beforeEach(() => {
        vi.clearAllMocks();
        getBookJobsMock.mockResolvedValue([]);
        createBookJobMock.mockResolvedValue({
            id: 99,
            book_id: 7,
            search_space_id: 1,
            job_type: "export_book",
            status: "queued",
            params: {},
            progress_current: 0,
            progress_total: 3,
        });
        updateBookMock.mockResolvedValue({
            id: 7,
            cover_config: {
                export_preset: {
                    template_id: "warm_fiction",
                    font_family: "serif_sc",
                    font_size_pt: 12.5,
                    line_height: 1.85,
                    header_text: "雾海手记",
                    footer_style: "page_number",
                    chapter_heading_style: "ornamental",
                },
            },
        });
    });

    it("recommends template by book_type, saves preset to cover_config, and passes options to export job", async () => {
        render(
            <BookExportPanel
                bookId={7}
                bookType="fiction"
                coverConfig={{ theme: "paper" }}
                exportEnabled={true}
                exportFormats={["markdown_zip", "epub", "pdf"]}
            />,
        );

        // Fiction book recommends warm_fiction with a 推荐 badge
        const warmCard = screen.getByRole("button", { name: /暖纸小说/ });
        expect(warmCard).toHaveAttribute("aria-pressed", "true");
        expect(warmCard.textContent).toContain("推荐");

        // Expand typography controls and adjust font_size_pt and header_text
        fireEvent.click(screen.getByRole("button", { name: /排版微调/ }));

        const fontSizeInput = screen.getByLabelText("正文字号");
        fireEvent.change(fontSizeInput, { target: { value: "12.5" } });

        const headerInput = screen.getByLabelText("页眉文字");
        fireEvent.change(headerInput, { target: { value: "雾海手记" } });

        // Save preset to Book.cover_config while preserving existing keys
        fireEvent.click(
            screen.getByRole("button", { name: /保存为本书默认模板/ }),
        );

        await waitFor(() => {
            expect(updateBookMock).toHaveBeenCalledWith(
                7,
                expect.objectContaining({
                    cover_config: expect.objectContaining({
                        theme: "paper",
                        export_preset: expect.objectContaining({
                            template_id: "warm_fiction",
                            font_size_pt: 12.5,
                            header_text: "雾海手记",
                        }),
                    }),
                }),
            );
        });

        // Trigger export job and verify full template params are passed
        fireEvent.click(screen.getByRole("button", { name: /开始编译导出/ }));

        await waitFor(() => {
            expect(createBookJobMock).toHaveBeenCalledWith(
                7,
                expect.objectContaining({
                    job_type: "export_book",
                    params: expect.objectContaining({
                        format: "markdown_zip",
                        template_id: "warm_fiction",
                        font_size_pt: 12.5,
                        header_text: "雾海手记",
                    }),
                }),
            );
        });
    });
});

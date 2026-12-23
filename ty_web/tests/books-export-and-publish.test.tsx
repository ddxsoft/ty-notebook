import * as React from "react"
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import * as api from "@/lib/api"
import { BookCompanionDrawer } from "@/components/books/book-companion-drawer"
import type { BookJobRead, BookRead } from "@/lib/api"

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
    return {
        ...actual,
        createBookJob: vi.fn(),
        getBookJobs: vi.fn(),
        downloadBookExport: vi.fn(),
        publishBookToReader: vi.fn(),
        createChapterSnapshot: vi.fn(),
    }
})

vi.mock("@/lib/use-taiyi-chat", async () => {
    const actual = await vi.importActual<typeof import("@/lib/use-taiyi-chat")>(
        "@/lib/use-taiyi-chat",
    )
    return {
        ...actual,
        useTaiyiChat: () => ({
            messages: [],
            setMessages: vi.fn(),
            input: "",
            setInput: vi.fn(),
            handleInputChange: vi.fn(),
            isLoading: false,
            error: null,
            sendMessage: vi.fn(),
            stop: vi.fn(),
        }),
    }
})

const BOOK: BookRead = {
    id: 1,
    search_space_id: 5,
    title: "研学与著书",
    book_type: "nonfiction",
    language: "zh-CN",
    status: "drafting",
    target_word_count: 60000,
    style_guide: {},
    source_scope: {},
    cover_config: {},
    linked_reader_item_id: null,
    total_chapters: 2,
    total_word_count: 200,
}

const EXPORT_JOB: BookJobRead = {
    id: 801,
    search_space_id: 5,
    book_id: 1,
    chapter_id: null,
    job_type: "export_book",
    status: "completed",
    params: { format: "epub" },
    progress_current: 3,
    progress_total: 3,
    result_payload: {
        filename: "研学与著书-1-20261223.epub",
        size_bytes: 204800,
        format: "epub",
    },
    artifact_path: "5/1/研学与著书-1-20261223.epub",
}

function renderDrawer(overrides: Partial<React.ComponentProps<typeof BookCompanionDrawer>> = {}) {
    return render(
        <BookCompanionDrawer
            book={BOOK}
            chapterId={1}
            chapterTitle="第一章 研究背景"
            aiEnabled
            open
            onClose={vi.fn()}
            onInsertAtCursor={vi.fn()}
            onAppendToChapter={vi.fn()}
            onCitationClick={vi.fn()}
            expectedVersion={3}
            exportEnabled
            exportFormats={["markdown_zip", "epub", "pdf", "docx"]}
            linkedReaderItemId={null}
            {...overrides}
        />,
    )
}

async function openExportTab() {
    fireEvent.click(await screen.findByRole("tab", { name: /版本与导出/ }))
    await screen.findByRole("button", { name: "开始编译导出" })
}

beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(api.getBookJobs).mockResolvedValue([EXPORT_JOB])
    vi.mocked(api.createBookJob).mockResolvedValue({
        ...EXPORT_JOB,
        id: 802,
        status: "queued",
        result_payload: null,
        artifact_path: null,
        progress_current: 0,
    })
    vi.mocked(api.downloadBookExport).mockResolvedValue(
        "研学与著书-1-20261223.epub",
    )
    vi.mocked(api.publishBookToReader).mockResolvedValue({
        reader_item_id: 77,
        created: true,
        total_chapters: 2,
        total_blocks: 42,
        inherited_translations: 0,
    })
    vi.mocked(api.createChapterSnapshot).mockResolvedValue({
        id: 9,
        book_id: 1,
        chapter_id: 1,
        version: 3,
        trigger: "manual",
        title: "第一章 研究背景",
        word_count: 20,
    })
})

describe("M4 export drawer and reader publish", () => {
    it("compiles the selected EPUB and PDF formats with the chosen paper size", async () => {
        renderDrawer()
        await openExportTab()

        fireEvent.click(screen.getByRole("button", { name: "选择导出格式 EPUB" }))
        fireEvent.click(screen.getByRole("button", { name: "选择导出格式 PDF" }))

        const paper = await screen.findByLabelText("PDF 纸张尺寸")
        fireEvent.change(paper, { target: { value: "6x9in" } })

        fireEvent.click(screen.getByRole("button", { name: "开始编译导出" }))

        await waitFor(() =>
            expect(api.createBookJob).toHaveBeenCalledWith(1, {
                job_type: "export_book",
                params: expect.objectContaining({
                    format: "epub",
                    pdf_page_size: "6x9in",
                    include_statuses: null,
                }),
            }),
        )
        expect(api.createBookJob).toHaveBeenCalledWith(1, {
            job_type: "export_book",
            params: expect.objectContaining({
                format: "pdf",
                pdf_page_size: "6x9in",
            }),
        })
    })

    it("lists completed exports and downloads through the authenticated blob helper", async () => {
        renderDrawer()
        await openExportTab()

        const row = await screen.findByTestId("export-job-801")
        expect(
            within(row).getByText("研学与著书-1-20261223.epub"),
        ).toBeInTheDocument()
        expect(within(row).getByText("EPUB")).toBeInTheDocument()
        expect(within(row).getByText("200 KB")).toBeInTheDocument()

        fireEvent.click(
            screen.getByRole("button", {
                name: "下载 研学与著书-1-20261223.epub",
            }),
        )
        await waitFor(() =>
            expect(api.downloadBookExport).toHaveBeenCalledWith(
                1,
                801,
                "研学与著书-1-20261223.epub",
            ),
        )

        const actual = await vi.importActual<typeof import("@/lib/api/books")>(
            "@/lib/api/books",
        )
        window.localStorage.setItem("auth_token", "jwt-123")
        const blob = new Blob(["PK"], { type: "application/zip" })
        const fetchMock = vi.fn().mockResolvedValue({
            ok: true,
            status: 200,
            headers: new Headers({
                "Content-Disposition":
                    'attachment; filename="book-1.zip"',
            }),
            blob: async () => blob,
        })
        vi.stubGlobal("fetch", fetchMock)
        const createObjectURL = vi.fn(() => "blob:preview")
        const revokeObjectURL = vi.fn()
        Object.defineProperty(URL, "createObjectURL", {
            value: createObjectURL,
            configurable: true,
        })
        Object.defineProperty(URL, "revokeObjectURL", {
            value: revokeObjectURL,
            configurable: true,
        })
        const clickSpy = vi
            .spyOn(HTMLAnchorElement.prototype, "click")
            .mockImplementation(() => {})

        const filename = await actual.downloadBookExport(1, 801)

        expect(fetchMock).toHaveBeenCalledWith(
            "/api/backend/books/1/exports/801/download",
            { headers: { Authorization: "Bearer jwt-123" } },
        )
        expect(createObjectURL).toHaveBeenCalledWith(blob)
        expect(revokeObjectURL).toHaveBeenCalledWith("blob:preview")
        expect(filename).toBe("book-1.zip")
        expect(clickSpy).toHaveBeenCalledTimes(1)
        clickSpy.mockRestore()
        window.localStorage.removeItem("auth_token")
    })

    it("disables the Word format when the backend lacks python-docx", async () => {
        renderDrawer({ exportFormats: ["markdown_zip", "epub"] })
        await openExportTab()

        const docx = screen.getByRole("button", {
            name: "选择导出格式 Word (.docx)",
        })
        expect(docx).toBeDisabled()
        expect(screen.getByText("后端未安装 python-docx")).toBeInTheDocument()
    })

    it("publishes to the reader and links to the generated reading item", async () => {
        renderDrawer()
        await openExportTab()

        fireEvent.click(
            screen.getByRole("button", { name: "发布到阅读器预览" }),
        )

        await waitFor(() =>
            expect(api.publishBookToReader).toHaveBeenCalledWith(1),
        )
        expect(await screen.findByText(/已发布 2 章 \/ 42 段/)).toBeInTheDocument()
        const link = screen.getByRole("link", {
            name: /在阅读器中打开/,
        })
        expect(link).toHaveAttribute("href", "/reader/77")
    })

    it("degrades gracefully when WRITING_EXPORT_ENABLED is off but keeps snapshots and reader publish", async () => {
        renderDrawer({ exportEnabled: false })
        await openExportTab()

        expect(
            screen.getByRole("button", { name: "开始编译导出" }),
        ).toBeDisabled()
        expect(
            screen.getByText(/WRITING_EXPORT_ENABLED=FALSE/),
        ).toBeInTheDocument()
        expect(
            screen.getByRole("button", { name: "快捷快照" }),
        ).not.toBeDisabled()
        expect(
            screen.getByRole("button", { name: "发布到阅读器预览" }),
        ).not.toBeDisabled()
    })

    it("polls active export jobs until they complete and reveal the download button", async () => {
        vi.mocked(api.getBookJobs)
            .mockResolvedValueOnce([
                {
                    ...EXPORT_JOB,
                    status: "running",
                    progress_current: 1,
                    progress_total: 3,
                    result_payload: { format: "epub" },
                },
            ])
            .mockResolvedValue([EXPORT_JOB])

        renderDrawer()
        await openExportTab()

        expect(await screen.findByText("导出中 1/3")).toBeInTheDocument()
        expect(
            await screen.findByRole(
                "button",
                { name: "下载 研学与著书-1-20261223.epub" },
                { timeout: 4000 },
            ),
        ).toBeInTheDocument()
        expect(vi.mocked(api.getBookJobs).mock.calls.length).toBeGreaterThanOrEqual(2)
    })
})

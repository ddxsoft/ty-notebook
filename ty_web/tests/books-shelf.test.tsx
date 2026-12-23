import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

const { push } = vi.hoisted(() => ({ push: vi.fn() }))

vi.mock("next/navigation", () => ({
    useRouter: () => ({ push }),
}))

vi.mock("@/lib/api", () => ({
    getWritingStatus: vi.fn(),
    getBookTemplates: vi.fn(),
    getBooks: vi.fn(),
    createBook: vi.fn(),
    updateBook: vi.fn(),
    deleteBook: vi.fn(),
}))

import * as api from "@/lib/api"
import { BooksShelf } from "@/components/books/books-shelf"
import type {
    BookRead,
    BookTemplate,
    WritingStatusResponse,
} from "@/lib/api/books"

const ENABLED_STATUS: WritingStatusResponse = {
    enabled: true,
    ai_enabled: true,
    export_enabled: true,
    writing_model: "deepseek-writer",
    temperature: 0.4,
    max_snapshots_per_chapter: 50,
    export_formats: ["markdown_zip", "epub"],
}

const TEMPLATES: BookTemplate[] = [
    {
        key: "nonfiction",
        name: "非虚构专著",
        description: "研究驱动型专著、深度报告与科普读物:论证严密、事实优先挂接引用。",
        style_guide: { tone: "清晰晓畅" },
        enabled_entity_types: ["glossary", "argument", "concept", "case"],
        default_target_word_count: 60000,
        initial_chapters: [{ chapter_key: "front-01", title: "序言", node_kind: "frontmatter", level: 1 }],
    },
    {
        key: "technical",
        name: "技术与工程书",
        description: "架构手册与实战指南:精准简洁、示例完整。",
        style_guide: { tone: "精准简洁" },
        enabled_entity_types: ["glossary", "concept"],
        default_target_word_count: 80000,
        initial_chapters: [{ chapter_key: "ch-01", title: "架构总览", node_kind: "chapter", level: 1 }],
    },
    {
        key: "academic",
        name: "学术专著 / 教材",
        description: "学术规范、客观第三人称、文献引用自动汇总。",
        style_guide: { tone: "学术" },
        enabled_entity_types: ["glossary", "argument"],
        default_target_word_count: 50000,
        initial_chapters: [{ chapter_key: "front-01", title: "导论", node_kind: "frontmatter", level: 1 }],
    },
    {
        key: "fiction",
        name: "虚构 / 小说",
        description: "长篇与中短篇小说:展示而非告知、去 AI 腔、锁定视角与人设时间线。",
        style_guide: { tone: "场景化" },
        enabled_entity_types: ["character", "world_rule", "timeline"],
        default_target_word_count: 100000,
        initial_chapters: [{ chapter_key: "part-01", title: "第一卷 启程", node_kind: "part", level: 1 }],
    },
]

function makeBook(overrides: Partial<BookRead> = {}): BookRead {
    return {
        id: 1,
        search_space_id: 5,
        created_by_id: null,
        title: "研究方法论",
        subtitle: "从问题到证据",
        author: "太一",
        book_type: "nonfiction",
        language: "zh-CN",
        status: "drafting",
        description: "简介",
        target_audience: "研究生",
        target_word_count: 60000,
        style_guide: {},
        source_scope: {},
        cover_config: {},
        linked_reader_item_id: null,
        total_chapters: 8,
        total_word_count: 12000,
        created_at: "2026-12-20T08:00:00Z",
        updated_at: "2026-12-23T09:00:00Z",
        ...overrides,
    }
}

describe("BooksShelf", () => {
    beforeEach(() => {
        vi.mocked(api.getWritingStatus).mockReset()
        vi.mocked(api.getBooks).mockReset()
        vi.mocked(api.getBookTemplates).mockReset()
        vi.mocked(api.createBook).mockReset()
        push.mockReset()
    })

    it("renders book cards with type badge, word progress and chapter counts", async () => {
        vi.mocked(api.getWritingStatus).mockResolvedValue(ENABLED_STATUS)
        vi.mocked(api.getBooks).mockResolvedValue({
            items: [makeBook()],
            total: 1,
        })

        render(<BooksShelf searchSpaceId={5} />)

        expect(await screen.findByText("研究方法论")).toBeInTheDocument()
        const card = screen.getByRole("article", {
            name: "书籍 研究方法论",
        })
        expect(within(card).getByText("非虚构专著")).toBeInTheDocument()
        expect(within(card).getByText(/12,000/)).toBeInTheDocument()
        expect(within(card).getByText(/60,000/)).toBeInTheDocument()
        expect(within(card).getByText("8 章")).toBeInTheDocument()
        expect(api.getBooks).toHaveBeenCalledWith(5)
    })

    it("shows an empty-state guide when no books exist yet", async () => {
        vi.mocked(api.getWritingStatus).mockResolvedValue(ENABLED_STATUS)
        vi.mocked(api.getBooks).mockResolvedValue({ items: [], total: 0 })

        render(<BooksShelf searchSpaceId={5} />)

        expect(await screen.findByText(/书架还空着/)).toBeInTheDocument()
        expect(
            screen.getByRole("button", { name: "新建书籍" }),
        ).toBeInTheDocument()
    })

    it("creates a book from the fiction template and navigates into the studio", async () => {
        vi.mocked(api.getWritingStatus).mockResolvedValue(ENABLED_STATUS)
        vi.mocked(api.getBooks).mockResolvedValue({ items: [], total: 0 })
        vi.mocked(api.getBookTemplates).mockResolvedValue(TEMPLATES)
        vi.mocked(api.createBook).mockResolvedValue(
            makeBook({ id: 42, title: "长夜", book_type: "fiction" }),
        )

        render(<BooksShelf searchSpaceId={5} />)

        fireEvent.click(await screen.findByRole("button", { name: "新建书籍" }))
        expect(await screen.findByRole("dialog")).toBeInTheDocument()

        const nonfictionOption = await screen.findByRole("button", {
            name: /非虚构专著/,
        })
        expect(nonfictionOption).toHaveAttribute("aria-pressed", "true")

        fireEvent.click(
            screen.getByRole("button", { name: /虚构 \/ 小说/ }),
        )
        expect(
            screen.getByText(/长篇与中短篇小说/),
        ).toBeInTheDocument()
        const targetInput = screen.getByLabelText("目标字数") as HTMLInputElement
        expect(targetInput.value).toBe("100000")

        fireEvent.change(screen.getByLabelText("书名"), {
            target: { value: "长夜" },
        })
        fireEvent.change(screen.getByLabelText("目标读者"), {
            target: { value: "类型文学读者" },
        })
        fireEvent.click(screen.getByRole("button", { name: "创建书籍" }))

        await waitFor(() => expect(api.createBook).toHaveBeenCalledTimes(1))
        expect(api.createBook).toHaveBeenCalledWith(
            expect.objectContaining({
                search_space_id: 5,
                title: "长夜",
                book_type: "fiction",
                target_word_count: 100000,
                target_audience: "类型文学读者",
                initialize_from_template: true,
            }),
        )
        await waitFor(() =>
            expect(push).toHaveBeenCalledWith("/books/42"),
        )
    })

    it("degrades gracefully when the writing module is disabled", async () => {
        vi.mocked(api.getWritingStatus).mockResolvedValue({
            ...ENABLED_STATUS,
            enabled: false,
            ai_enabled: false,
            export_enabled: false,
            export_formats: [],
        })

        render(<BooksShelf searchSpaceId={5} />)

        expect(
            await screen.findByText(/书籍写作模块已关闭/),
        ).toBeInTheDocument()
        expect(api.getBooks).not.toHaveBeenCalled()
        expect(
            screen.queryByRole("button", { name: "新建书籍" }),
        ).not.toBeInTheDocument()
    })

    it("filters the shelf by book type", async () => {
        vi.mocked(api.getWritingStatus).mockResolvedValue(ENABLED_STATUS)
        vi.mocked(api.getBooks).mockResolvedValue({
            items: [
                makeBook(),
                makeBook({
                    id: 2,
                    title: "长夜",
                    book_type: "fiction",
                    total_word_count: 30000,
                    target_word_count: 100000,
                    total_chapters: 12,
                }),
            ],
            total: 2,
        })

        render(<BooksShelf searchSpaceId={5} />)

        expect(await screen.findByText("研究方法论")).toBeInTheDocument()
        fireEvent.click(screen.getByRole("button", { name: "小说" }))
        await waitFor(() =>
            expect(screen.queryByText("研究方法论")).not.toBeInTheDocument(),
        )
        expect(screen.getByText("长夜")).toBeInTheDocument()
    })

    it("matches English titles case-insensitively when searching", async () => {
        vi.mocked(api.getWritingStatus).mockResolvedValue(ENABLED_STATUS)
        vi.mocked(api.getBooks).mockResolvedValue({
            items: [
                makeBook({ id: 1, title: "DeepAgents Architecture" }),
                makeBook({ id: 2, title: "研究方法论" }),
            ],
            total: 2,
        })

        render(<BooksShelf searchSpaceId={5} />)
        expect(
            await screen.findByText("DeepAgents Architecture"),
        ).toBeInTheDocument()

        fireEvent.change(screen.getByLabelText("搜索书名"), {
            target: { value: "deepagents" },
        })
        expect(screen.getByText("DeepAgents Architecture")).toBeInTheDocument()
        expect(screen.queryByText("研究方法论")).not.toBeInTheDocument()
    })
})

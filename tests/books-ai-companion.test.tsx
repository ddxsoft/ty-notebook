import * as React from "react"
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

const { push } = vi.hoisted(() => ({ push: vi.fn() }))
const { sendMessage, stop } = vi.hoisted(() => ({
    sendMessage: vi.fn(),
    stop: vi.fn(),
}))

vi.mock("next/navigation", () => ({
    useRouter: () => ({ push }),
}))

vi.mock("@/components/app-shell", () => ({
    AppShell: ({
        children,
    }: {
        children: (props: {
            searchSpaces: []
            activeSpaceId: number
            setActiveSpaceId: () => void
            searchQuery: string
            setSearchQuery: () => void
        }) => React.ReactNode
    }) => (
        <div data-testid="app-shell">
            {children({
                searchSpaces: [],
                activeSpaceId: 5,
                setActiveSpaceId: () => {},
                searchQuery: "",
                setSearchQuery: () => {},
            })}
        </div>
    ),
}))

vi.mock("@/components/citation-drawer", () => ({
    CitationDrawer: ({
        citationId,
        onClose,
    }: {
        citationId: string | null
        onClose: () => void
    }) =>
        citationId ? (
            <div role="dialog" aria-label="引用验签">
                <span>验签 {citationId}</span>
                <button type="button" onClick={onClose}>
                    关闭验签
                </button>
            </div>
        ) : null,
}))

const ASSISTANT_MESSAGE = {
    id: "assistant-1",
    role: "assistant" as const,
    content: "补一条论据：结构决定性质[citation:zk-1]。",
    createdAt: new Date(),
    citations: {
        "zk-1": {
            source: "zenkb",
            chunk_id: "c1",
            document_id: "d1",
            title: "证据来源",
        },
    },
    zenkbMetrics: [],
}

const chatState: {
    messages: Array<typeof ASSISTANT_MESSAGE>
    setMessages: () => void
    input: string
    setInput: () => void
    handleInputChange: () => void
    isLoading: boolean
    error: string | null
    sendMessage: typeof sendMessage
    stop: typeof stop
} = {
    messages: [],
    setMessages: vi.fn(),
    input: "",
    setInput: vi.fn(),
    handleInputChange: vi.fn(),
    isLoading: false,
    error: null,
    sendMessage,
    stop,
}

vi.mock("@/lib/use-taiyi-chat", async () => {
    const actual = await vi.importActual<typeof import("@/lib/use-taiyi-chat")>(
        "@/lib/use-taiyi-chat",
    )
    return {
        ...actual,
        useTaiyiChat: () => chatState,
    }
})

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
    return {
        ...actual,
        getBook: vi.fn(),
        getBookChapters: vi.fn(),
        getBookChapter: vi.fn(),
        updateBookChapter: vi.fn(),
        createBookChapter: vi.fn(),
        deleteBookChapter: vi.fn(),
        reorderBookChapters: vi.fn(),
        getChapterSnapshots: vi.fn(),
        createChapterSnapshot: vi.fn(),
        getChapterSnapshotDiff: vi.fn(),
        restoreChapterSnapshot: vi.fn(),
        updateBook: vi.fn(),
        getWritingStatus: vi.fn(),
        getThreads: vi.fn(),
        getThreadHistory: vi.fn(),
        createChatThread: vi.fn(),
        createBookEntity: vi.fn(),
        updateBookEntity: vi.fn(),
        deleteBookEntity: vi.fn(),
        getBookEntities: vi.fn(),
        getBookMergedGlossary: vi.fn(),
        streamBookInlineEdit: vi.fn(),
    }
})

import * as api from "@/lib/api"
import { BookStudioShell } from "@/components/books/book-studio-shell"
import type {
    BookRead,
    ChapterOutlineItem,
    ChapterRead,
} from "@/lib/api/books"

const BOOK: BookRead = {
    id: 1,
    search_space_id: 5,
    created_by_id: null,
    title: "研究方法论",
    subtitle: null,
    author: "太一",
    book_type: "nonfiction",
    language: "zh-CN",
    status: "drafting",
    description: null,
    target_audience: "研究生",
    target_word_count: 60000,
    style_guide: {},
    source_scope: {},
    cover_config: {},
    linked_reader_item_id: null,
    total_chapters: 1,
    total_word_count: 40,
    created_at: null,
    updated_at: null,
}

const OUTLINE: ChapterOutlineItem[] = [
    {
        id: 2,
        book_id: 1,
        parent_id: null,
        chapter_key: "ch-01",
        node_kind: "chapter",
        order_index: 0,
        level: 1,
        title: "第一章 引言",
        status: "drafting",
        outline_brief: "交代背景",
        word_count: 20,
        target_word_count: 2000,
        version: 4,
        updated_at: null,
        children: [],
    },
]

const SELECTED = "总而言之，这是一个双刃剑。"

const CHAPTER: ChapterRead = {
    id: 2,
    book_id: 1,
    parent_id: null,
    chapter_key: "ch-01",
    node_kind: "chapter",
    order_index: 0,
    level: 1,
    title: "第一章 引言",
    status: "drafting",
    outline_brief: "交代背景",
    beat_sheet: [],
    content_md: `${SELECTED}其余正文。`,
    summary: null,
    summary_is_manual: false,
    citations_json: {},
    word_count: 20,
    target_word_count: 2000,
    content_hash: "h",
    version: 4,
    created_at: null,
    updated_at: null,
}

const STATUS = {
    enabled: true,
    ai_enabled: true,
    export_enabled: true,
    writing_model: "gpt-4o",
    temperature: 0.4,
    max_snapshots_per_chapter: 50,
    export_formats: [],
}

beforeEach(() => {
    vi.clearAllMocks()
    chatState.messages = []
    vi.mocked(api.getBook).mockResolvedValue(BOOK)
    vi.mocked(api.getBookChapters).mockResolvedValue(OUTLINE)
    vi.mocked(api.getBookChapter).mockResolvedValue(CHAPTER)
    vi.mocked(api.getWritingStatus).mockResolvedValue(STATUS)
    vi.mocked(api.getThreads).mockResolvedValue({
        threads: [],
        archived_threads: [],
    } as never)
    vi.mocked(api.createChatThread).mockResolvedValue({
        id: 77,
        title: "伴写 · 研究方法论",
        archived: false,
    } as never)
    vi.mocked(api.getBookEntities).mockResolvedValue([])
    vi.mocked(api.getBookMergedGlossary).mockResolvedValue([])
    vi.mocked(api.updateBookChapter).mockImplementation(
        async (_bookId, _chapterId, payload) => ({
            ...CHAPTER,
            content_md: payload.content_md ?? CHAPTER.content_md,
            version: CHAPTER.version + 1,
        }) as ChapterRead,
    )
})

function selectText() {
    const textarea = screen.getByLabelText("章节正文") as HTMLTextAreaElement
    textarea.selectionStart = 0
    textarea.selectionEnd = SELECTED.length
    fireEvent.select(textarea)
    fireEvent.mouseUp(textarea)
    return textarea
}

describe("BookStudioShell AI companion", () => {
    it("shows the inline AI bar for a selection and renders a red/green diff", async () => {
        vi.mocked(api.streamBookInlineEdit).mockImplementation(
            async (_b, _c, _payload, callbacks) => {
                callbacks?.onDelta?.("克制")
                callbacks?.onDelta?.("的表述。")
                callbacks?.onDone?.({
                    replacement_text: "克制的表述。",
                    diff: {
                        added_lines: 1,
                        removed_lines: 1,
                        lines: [
                            { op: "delete", old_line: 1, new_line: null, text: SELECTED },
                            { op: "insert", old_line: null, new_line: 1, text: "克制的表述。" },
                        ],
                    },
                })
            },
        )

        render(<BookStudioShell bookId={1} />)
        await screen.findByLabelText("章节正文")

        expect(screen.queryByTestId("inline-ai-diff-bar")).toBeNull()
        selectText()

        const bar = await screen.findByTestId("inline-ai-diff-bar")
        for (const label of [
            "扩写",
            "精简",
            "学术化",
            "通俗化",
            "补证据",
            "去 AI 味",
        ]) {
            expect(
                within(bar).getByRole("button", { name: label }),
            ).toBeInTheDocument()
        }

        fireEvent.click(within(bar).getByRole("button", { name: "去 AI 味" }))
        await waitFor(() => expect(api.streamBookInlineEdit).toHaveBeenCalled())
        const [, , payload] = vi.mocked(api.streamBookInlineEdit).mock.calls[0]
        expect(payload.action).toBe("de_ai")
        expect(payload.selected_text).toBe(SELECTED)

        const diff = await screen.findByText(/克制的表述。/)
        expect(diff.closest("p")).toHaveClass("bg-emerald-500/10")
        expect(screen.getByText("采纳（自动留快照）")).toBeInTheDocument()
    })

    it("adopts the rewrite with ai_pre_apply snapshot and leaves text on dismiss", async () => {
        let finish: (payload: {
            replacement_text: string
            diff: {
                added_lines: number
                removed_lines: number
                lines: Array<{ op: "insert"; old_line: null; new_line: number; text: string }>
            }
        }) => void = () => {}
        vi.mocked(api.streamBookInlineEdit).mockImplementation(
            async (_b, _c, _payload, callbacks) => {
                callbacks?.onStart?.({ action: "de_ai", book_id: 1, chapter_id: 2 })
                finish = (payload) => callbacks?.onDone?.(payload)
            },
        )

        render(<BookStudioShell bookId={1} />)
        await screen.findByLabelText("章节正文")
        selectText()
        const bar = await screen.findByTestId("inline-ai-diff-bar")
        fireEvent.click(within(bar).getByRole("button", { name: "去 AI 味" }))
        await waitFor(() => expect(api.streamBookInlineEdit).toHaveBeenCalled())

        act(() => {
            finish({
                replacement_text: "克制的表述。",
                diff: {
                    added_lines: 1,
                    removed_lines: 1,
                    lines: [
                        { op: "insert", old_line: null, new_line: 1, text: "克制的表述。" },
                    ],
                },
            })
        })
        const adopt = await screen.findByText("采纳（自动留快照）")
        fireEvent.click(adopt)

        await waitFor(() => expect(api.updateBookChapter).toHaveBeenCalled())
        const [, , payload] = vi.mocked(api.updateBookChapter).mock.calls[0]
        expect(payload.expected_version).toBe(4)
        expect(payload.snapshot_trigger).toBe("ai_pre_apply")
        expect(payload.snapshot_label).toBe("AI 去 AI 味前")
        expect(payload.content_md).toBe("克制的表述。其余正文。")

        vi.mocked(api.updateBookChapter).mockClear()
        const textarea = screen.getByLabelText("章节正文") as HTMLTextAreaElement
        textarea.selectionStart = 0
        textarea.selectionEnd = 8
        fireEvent.select(textarea)
        const secondBar = await screen.findByTestId("inline-ai-diff-bar")
        fireEvent.click(
            within(secondBar).getByRole("button", { name: "放弃划词改写" }),
        )
        expect(api.updateBookChapter).not.toHaveBeenCalled()
        expect(
            (screen.getByLabelText("章节正文") as HTMLTextAreaElement).value,
        ).toContain("克制的表述。")
    })

    it("sends companion messages with book/chapter binding and inserts at the caret", async () => {
        const first = render(<BookStudioShell bookId={1} />)
        await screen.findByLabelText("章节正文")

        fireEvent.click(screen.getByRole("button", { name: "AI 伴写" }))
        const drawer = await screen.findByTestId("book-companion-drawer")
        expect(within(drawer).getByText("当前章 · 第一章 引言")).toBeInTheDocument()

        fireEvent.click(
            within(drawer).getByRole("button", { name: "从知识库补一条论据" }),
        )

        await waitFor(() => expect(sendMessage).toHaveBeenCalled())
        const options = sendMessage.mock.calls[0][0]
        expect(options.bookId).toBe(1)
        expect(options.chapterId).toBe(2)
        expect(options.searchSpaceId).toBe(5)
        first.unmount()

        chatState.messages = [ASSISTANT_MESSAGE]
        render(<BookStudioShell bookId={1} />)
        await screen.findByLabelText("章节正文")
        fireEvent.click(screen.getByRole("button", { name: "AI 伴写" }))
        const secondDrawer = await screen.findByTestId("book-companion-drawer")
        fireEvent.click(
            within(secondDrawer).getByRole("button", { name: /插入到光标处/ }),
        )
        await waitFor(() =>
            expect(
                (screen.getByLabelText("章节正文") as HTMLTextAreaElement).value,
            ).toContain("补一条论据"),
        )
    })

    it("opens the citation drawer for a zenkb citation in the companion answer", async () => {
        chatState.messages = [ASSISTANT_MESSAGE]
        render(<BookStudioShell bookId={1} />)
        await screen.findByLabelText("章节正文")
        fireEvent.click(screen.getByRole("button", { name: "AI 伴写" }))
        await screen.findByTestId("book-companion-drawer")

        fireEvent.click(
            screen.getByRole("button", { name: "zk-1" }),
        )
        const citationDialog = await screen.findByRole("dialog", {
            name: "引用验签",
        })
        expect(within(citationDialog).getByText("验签 zk-1")).toBeInTheDocument()
    })

    it("degrades gracefully when writing AI is disabled", async () => {
        vi.mocked(api.getWritingStatus).mockResolvedValue({
            ...STATUS,
            ai_enabled: false,
        })
        render(<BookStudioShell bookId={1} />)
        await screen.findByLabelText("章节正文")

        selectText()
        expect(screen.queryByTestId("inline-ai-diff-bar")).toBeNull()

        fireEvent.click(screen.getByRole("button", { name: "AI 伴写" }))
        const drawer = await screen.findByTestId("book-companion-drawer")
        expect(
            within(drawer).getByText(
                "写作 AI 已关闭（WRITING_AI_ENABLED=FALSE）——手工写作、快照与真相库仍完全可用。",
            ),
        ).toBeInTheDocument()
        expect(within(drawer).queryByLabelText("伴写输入")).toBeNull()
    })

    it("resets stale diff on selection change and merges inline evidence citations on adopt", async () => {
        vi.mocked(api.streamBookInlineEdit).mockImplementation(
            async (_b, _c, _payload, callbacks) => {
                callbacks?.onCitationMap?.({
                    "42": {
                        source: "local",
                        chunk_id: "42",
                        document_id: "42",
                        title: "实验报告",
                    },
                })
                callbacks?.onDone?.({
                    replacement_text: "有证据的表述[citation:42]。",
                    diff: {
                        added_lines: 1,
                        removed_lines: 1,
                        lines: [
                            {
                                op: "insert",
                                old_line: null,
                                new_line: 1,
                                text: "有证据的表述[citation:42]。",
                            },
                        ],
                    },
                    citations: {
                        "42": {
                            source: "local",
                            chunk_id: "42",
                            document_id: "42",
                            title: "实验报告",
                        },
                    },
                })
            },
        )

        render(<BookStudioShell bookId={1} />)
        const textarea = (await screen.findByLabelText(
            "章节正文",
        )) as HTMLTextAreaElement
        selectText()
        const bar = await screen.findByTestId("inline-ai-diff-bar")
        fireEvent.click(within(bar).getByRole("button", { name: "补证据" }))
        expect(await screen.findByText("采纳（自动留快照）")).toBeInTheDocument()

        // Changing selection resets the stale diff card so it cannot overwrite the new range.
        textarea.selectionStart = SELECTED.length
        textarea.selectionEnd = textarea.value.length
        fireEvent.select(textarea)
        await waitFor(() =>
            expect(screen.queryByText("采纳（自动留快照）")).toBeNull(),
        )

        // Trigger again on the new selection and adopt: citations_json must merge "42".
        const refreshedBar = await screen.findByTestId("inline-ai-diff-bar")
        fireEvent.click(
            within(refreshedBar).getByRole("button", { name: "补证据" }),
        )
        fireEvent.click(await screen.findByText("采纳（自动留快照）"))
        await waitFor(() => expect(api.updateBookChapter).toHaveBeenCalled())
        const [, , payload] = vi.mocked(api.updateBookChapter).mock.calls[0]
        expect(payload.citations_json).toMatchObject({
            "42": expect.objectContaining({ title: "实验报告" }),
        })
    })
})

function within(scope: HTMLElement) {
    return {
        getByRole: (role: string, options?: { name?: string | RegExp }) =>
            screen.getByRole(role, { ...options, container: scope } as never),
        getByText: (text: string | RegExp) => screen.getByText(text),
        getByLabelText: (text: string) =>
            screen.getByLabelText(text, { container: scope } as never),
        queryByLabelText: (text: string) =>
            screen.queryByLabelText(text, { container: scope } as never),
    }
}

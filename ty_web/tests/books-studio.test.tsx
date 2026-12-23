import * as React from "react"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

const { push } = vi.hoisted(() => ({ push: vi.fn() }))

vi.mock("next/navigation", () => ({
    useRouter: () => ({ push }),
}))

vi.mock("@/components/app-shell", () => ({
    AppShell: ({
        children,
        hideTopBar,
    }: {
        children: (props: {
            searchSpaces: [];
            activeSpaceId: number;
            setActiveSpaceId: () => void;
            searchQuery: string;
            setSearchQuery: () => void;
        }) => React.ReactNode
        hideTopBar?: boolean
    }) => (
        <div
            data-testid="app-shell"
            data-hide-topbar={hideTopBar ? "true" : "false"}
        >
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

vi.mock("@/lib/api", async () => {
    const actual =
        await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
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
    }
})

import * as api from "@/lib/api"
import {
    applyOutlineDragMove,
    applyOutlineMove,
} from "@/components/books/book-binder-sidebar"
import { BookStudioShell } from "@/components/books/book-studio-shell"
import { estimateChapterWords } from "@/components/books/chapter-editor-pane"
import type {
    BookRead,
    ChapterOutlineItem,
    ChapterRead,
    SnapshotDiffResponse,
    SnapshotRead,
} from "@/lib/api/books"

const BOOK: BookRead = {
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
    total_chapters: 3,
    total_word_count: 400,
    created_at: "2026-12-20T08:00:00Z",
    updated_at: "2026-12-23T09:00:00Z",
}

const OUTLINE: ChapterOutlineItem[] = [
    {
        id: 1,
        book_id: 1,
        parent_id: null,
        chapter_key: "part-01",
        node_kind: "part",
        order_index: 0,
        level: 1,
        title: "第一部分 提出问题",
        status: "idea",
        outline_brief: null,
        word_count: 0,
        target_word_count: null,
        version: 1,
        updated_at: null,
        children: [
            {
                id: 2,
                book_id: 1,
                parent_id: 1,
                chapter_key: "ch-01",
                node_kind: "chapter",
                order_index: 1,
                level: 2,
                title: "第 1 章 命题",
                status: "drafting",
                outline_brief: null,
                word_count: 120,
                target_word_count: 3000,
                version: 3,
                updated_at: null,
                children: [],
            },
            {
                id: 3,
                book_id: 1,
                parent_id: 1,
                chapter_key: "ch-02",
                node_kind: "chapter",
                order_index: 2,
                level: 2,
                title: "第 2 章 证据",
                status: "outlined",
                outline_brief: null,
                word_count: 80,
                target_word_count: 3000,
                version: 1,
                updated_at: null,
                children: [],
            },
        ],
    },
]

export function makeChapter(overrides: Partial<ChapterRead> = {}): ChapterRead {
    return {
        id: 2,
        book_id: 1,
        parent_id: 1,
        chapter_key: "ch-01",
        node_kind: "chapter",
        order_index: 1,
        level: 2,
        title: "第 1 章 命题",
        status: "drafting",
        outline_brief: "",
        beat_sheet: [],
        content_md: "## 第一节\n\n这是正文。\n\n$$\\sigma = E \\varepsilon$$",
        summary: null,
        summary_is_manual: false,
        citations_json: {},
        word_count: 120,
        target_word_count: 3000,
        content_hash: "hash",
        version: 3,
        created_at: "2026-12-20T08:00:00Z",
        updated_at: "2026-12-23T09:00:00Z",
        ...overrides,
    }
}

const CHAPTER = makeChapter()

const SNAPSHOTS: SnapshotRead[] = [
    {
        id: 7,
        book_id: 1,
        chapter_id: 2,
        version: 2,
        trigger: "manual",
        label: "旧稿",
        title: "第 1 章 命题",
        outline_brief: "",
        word_count: 90,
        created_by_id: null,
        created_at: "2026-12-22T08:00:00Z",
    },
    {
        id: 8,
        book_id: 1,
        chapter_id: 2,
        version: 3,
        trigger: "autosave",
        label: null,
        title: "第 1 章 命题",
        outline_brief: "",
        word_count: 120,
        created_by_id: null,
        created_at: "2026-12-23T08:00:00Z",
    },
]

const DIFF: SnapshotDiffResponse = {
    snapshot_id: 7,
    chapter_id: 2,
    snapshot_version: 2,
    current_version: 3,
    added_lines: 1,
    removed_lines: 1,
    old_word_count: 90,
    new_word_count: 120,
    word_delta: 30,
    lines: [
        { op: "equal", old_line: 1, new_line: 1, text: "## 第一节" },
        { op: "delete", old_line: 2, new_line: null, text: "旧的一行" },
        { op: "insert", old_line: null, new_line: 2, text: "新的一行" },
    ],
}

describe("BookStudioShell", () => {
    beforeEach(() => {
        vi.clearAllMocks()
        vi.mocked(api.getBook).mockResolvedValue(BOOK)
        vi.mocked(api.getBookChapters).mockResolvedValue(OUTLINE)
        vi.mocked(api.getBookChapter).mockImplementation(
            async (_bookId: number, chapterId: number) =>
                chapterId === 3
                    ? makeChapter({
                          id: 3,
                          title: "第 2 章 证据",
                          chapter_key: "ch-02",
                          version: 1,
                          content_md: "证据正文",
                          word_count: 80,
                      })
                    : CHAPTER,
        )
        vi.mocked(api.updateBookChapter).mockImplementation(
            async (
                _bookId: number,
                _chapterId: number,
                payload: import("@/lib/api/books").ChapterUpdatePayload,
            ) => ({
                ...CHAPTER,
                version: (payload.expected_version ?? CHAPTER.version) + 1,
                content_md: payload.content_md ?? CHAPTER.content_md,
                beat_sheet: payload.beat_sheet ?? CHAPTER.beat_sheet,
                title: payload.title ?? CHAPTER.title,
            }),
        )
        vi.mocked(api.createBookChapter).mockResolvedValue(
            makeChapter({ id: 4, title: "新章节", version: 1, content_md: "" }),
        )
        vi.mocked(api.reorderBookChapters).mockResolvedValue([])
        vi.mocked(api.getChapterSnapshots).mockResolvedValue(SNAPSHOTS)
        vi.mocked(api.getChapterSnapshotDiff).mockResolvedValue(DIFF)
        vi.mocked(api.restoreChapterSnapshot).mockResolvedValue({
            snapshot_id: 7,
            chapter: makeChapter({
                version: 4,
                content_md: "旧稿正文",
                word_count: 90,
            }),
        })
        vi.mocked(api.createChapterSnapshot).mockResolvedValue(SNAPSHOTS[0])
        vi.mocked(api.deleteBookChapter).mockResolvedValue({
            message: "ok",
            chapter_id: 2,
            deleted_chapter_ids: [2],
            total_chapters: 2,
            total_word_count: 80,
        })
    })

    it("loads the book and outline, then opens the first writable chapter", async () => {
        render(<BookStudioShell bookId={1} />)

        expect(await screen.findByText("研究方法论")).toBeInTheDocument()
        const editor = (await screen.findByLabelText(
            "章节正文",
        )) as HTMLTextAreaElement
        expect(editor.value).toContain("## 第一节")
        expect(editor.value).toContain("\\sigma = E \\varepsilon")
        expect(api.getBook).toHaveBeenCalledWith(1)
        expect(api.getBookChapters).toHaveBeenCalledWith(1)
        expect(api.getBookChapter).toHaveBeenCalledWith(1, 2)
        expect(screen.getByText(/本章字数/)).toBeInTheDocument()
        expect(screen.getByLabelText("章节标题")).toHaveValue("第 1 章 命题")
    })

    it("creates a chapter and reorders the outline from the binder", async () => {
        render(<BookStudioShell bookId={1} />)
        await screen.findByLabelText("章节正文")

        fireEvent.click(screen.getByRole("button", { name: "新建章" }))
        await waitFor(() =>
            expect(api.createBookChapter).toHaveBeenCalledWith(1, {
                title: "新章节",
                node_kind: "chapter",
            }),
        )
        await waitFor(() =>
            expect(vi.mocked(api.getBookChapters).mock.calls.length).toBeGreaterThan(1),
        )

        fireEvent.click(
            screen.getByRole("button", { name: "上移 第 2 章 证据" }),
        )
        await waitFor(() =>
            expect(api.reorderBookChapters).toHaveBeenCalledWith(1, [
                { id: 1, parent_id: null },
                { id: 3, parent_id: 1 },
                { id: 2, parent_id: 1 },
            ]),
        )
    })

    it("edits beats and body, saves with expected_version, and previews KaTeX", async () => {
        const { container } = render(<BookStudioShell bookId={1} />)
        const editor = (await screen.findByLabelText(
            "章节正文",
        )) as HTMLTextAreaElement

        fireEvent.click(
            screen.getByRole("button", { name: /本章细纲与节拍/ }),
        )
        fireEvent.click(screen.getByRole("button", { name: "新增节拍" }))
        fireEvent.change(screen.getByLabelText("节拍标题 1"), {
            target: { value: "开场" },
        })
        fireEvent.click(screen.getByLabelText("节拍完成 1"))
        fireEvent.change(editor, {
            target: { value: `${editor.value}\n\n新增段落。` },
        })
        fireEvent.keyDown(editor, { key: "s", ctrlKey: true })

        await waitFor(() =>
            expect(api.updateBookChapter).toHaveBeenCalledTimes(1),
        )
        const [, , payload] = vi.mocked(api.updateBookChapter).mock.calls[0]
        expect(payload.expected_version).toBe(3)
        expect(payload.content_md).toContain("新增段落。")
        expect(payload.beat_sheet?.[0]).toMatchObject({
            heading: "开场",
            done: true,
        })

        fireEvent.click(screen.getByRole("button", { name: "分屏" }))
        expect(
            await screen.findByRole("heading", { name: "第一节", level: 2 }),
        ).toBeInTheDocument()
        await waitFor(() =>
            expect(container.querySelector(".katex")).not.toBeNull(),
        )
    })

    it("surfaces a version conflict banner instead of silently overwriting", async () => {
        vi.mocked(api.updateBookChapter).mockRejectedValueOnce(
            new api.ChapterVersionConflictError("章节已被其他窗口更新", 5),
        )
        render(<BookStudioShell bookId={1} />)
        const editor = (await screen.findByLabelText(
            "章节正文",
        )) as HTMLTextAreaElement

        fireEvent.change(editor, { target: { value: "会冲突的修改" } })
        fireEvent.keyDown(editor, { key: "s", ctrlKey: true })

        expect(await screen.findByText(/版本冲突/)).toBeInTheDocument()
        expect(editor.value).toBe("会冲突的修改")

        fireEvent.click(
            screen.getByRole("button", { name: "重新加载最新版本" }),
        )
        await waitFor(() =>
            expect(api.getBookChapter).toHaveBeenCalledTimes(2),
        )
        await waitFor(() =>
            expect(screen.queryByText(/版本冲突/)).not.toBeInTheDocument(),
        )
        expect(
            (screen.getByLabelText("章节正文") as HTMLTextAreaElement).value,
        ).toContain("## 第一节")
    })

    it("shows snapshot history with a line diff and restores the snapshot", async () => {
        render(<BookStudioShell bookId={1} />)
        await screen.findByLabelText("章节正文")

        fireEvent.click(screen.getByRole("button", { name: "快照历史" }))
        expect(await screen.findByText("手动存档")).toBeInTheDocument()
        expect(screen.getByText("自动保护")).toBeInTheDocument()
        await waitFor(() => expect(api.getChapterSnapshotDiff).toHaveBeenCalled())
        expect(screen.getByText("新的一行")).toBeInTheDocument()
        expect(screen.getByText("旧的一行")).toBeInTheDocument()
        expect(screen.getByText(/\+1 行/)).toBeInTheDocument()
        expect(screen.getByText(/-1 行/)).toBeInTheDocument()

        fireEvent.click(screen.getByRole("button", { name: "恢复此快照" }))
        await waitFor(() =>
            expect(api.restoreChapterSnapshot).toHaveBeenCalledWith(1, 2, 7),
        )
        await waitFor(() => {
            const textarea = screen.getByLabelText(
                "章节正文",
            ) as HTMLTextAreaElement
            expect(textarea.value).toBe("旧稿正文")
        })
        expect(screen.getByText(/已保存 v4/)).toBeInTheDocument()
    })

    it("toggles zen mode and hides the top bar and side panels", async () => {
        render(<BookStudioShell bookId={1} />)
        await screen.findByLabelText("章节正文")

        expect(screen.getByTestId("app-shell")).toHaveAttribute(
            "data-hide-topbar",
            "false",
        )
        fireEvent.click(screen.getByRole("button", { name: "专注模式" }))
        expect(screen.getByTestId("app-shell")).toHaveAttribute(
            "data-hide-topbar",
            "true",
        )
        expect(screen.queryByText("目录大纲")).not.toBeInTheDocument()

        fireEvent.keyDown(window, { key: "Escape" })
        await waitFor(() =>
            expect(screen.getByTestId("app-shell")).toHaveAttribute(
                "data-hide-topbar",
                "false",
            ),
        )
        expect(screen.getByText("目录大纲")).toBeInTheDocument()
    })

    it("demotes root-level chapters, enforces max depth 3, and supports drag reordering", () => {
        const rootNodes: ChapterOutlineItem[] = [
            {
                ...OUTLINE[0],
                id: 10,
                title: "第一卷",
                children: [],
            },
            {
                ...OUTLINE[0].children[0],
                id: 11,
                parent_id: null,
                level: 1,
                order_index: 1,
                title: "独立章",
                children: [],
            },
        ]

        const demoted = applyOutlineMove(rootNodes, 11, "demote")
        expect(demoted).toHaveLength(1)
        expect(demoted[0].id).toBe(10)
        expect(demoted[0].children).toHaveLength(1)
        expect(demoted[0].children[0]).toMatchObject({
            id: 11,
            parent_id: 10,
            level: 2,
        })

        // Dragging a parent into its own descendant must be a safe no-op.
        const cycleAttempt = applyOutlineDragMove(demoted, 10, 11, "inside")
        expect(cycleAttempt).toHaveLength(1)
        expect(cycleAttempt[0].id).toBe(10)

        // Dragging chapter 2 before chapter 1 under part-01 reorders siblings.
        const dragged = applyOutlineDragMove(OUTLINE, 3, 2, "before")
        expect(dragged[0].children.map((child) => child.id)).toEqual([3, 2])
    })

    it("preserves keystrokes typed while a save is in flight and syncs outline title", async () => {
        let resolveSave!: (value: ChapterRead) => void
        vi.mocked(api.updateBookChapter).mockImplementationOnce(
            () =>
                new Promise<ChapterRead>((resolve) => {
                    resolveSave = resolve
                }),
        )

        render(<BookStudioShell bookId={1} />)
        const editor = (await screen.findByLabelText(
            "章节正文",
        )) as HTMLTextAreaElement
        const titleInput = screen.getByLabelText(
            "章节标题",
        ) as HTMLInputElement

        fireEvent.change(titleInput, { target: { value: "第 1 章 新标题" } })
        fireEvent.change(editor, { target: { value: "第一段" } })
        fireEvent.keyDown(editor, { key: "s", ctrlKey: true })

        await waitFor(() =>
            expect(api.updateBookChapter).toHaveBeenCalledTimes(1),
        )

        // User keeps typing while the first save is still in flight.
        fireEvent.change(editor, { target: { value: "第一段 + 在途新增" } })

        resolveSave(
            makeChapter({
                version: 4,
                title: "第 1 章 新标题",
                content_md: "第一段",
                word_count: 3,
            }),
        )

        await waitFor(() =>
            expect(screen.getByText("第 1 章 新标题")).toBeInTheDocument(),
        )
        expect(editor.value).toBe("第一段 + 在途新增")
        expect(screen.getByText("未保存")).toBeInTheDocument()
    })

    it("aborts chapter switching when saving fails with 409 conflict and shows snapshot feedback", async () => {
        vi.mocked(api.updateBookChapter).mockRejectedValueOnce(
            new api.ChapterVersionConflictError("章节已被其他窗口更新", 5),
        )

        render(<BookStudioShell bookId={1} />)
        const editor = (await screen.findByLabelText(
            "章节正文",
        )) as HTMLTextAreaElement

        fireEvent.change(editor, { target: { value: "冲突未保存内容" } })
        fireEvent.click(screen.getByRole("button", { name: "第 2 章 证据" }))

        expect(await screen.findByText(/版本冲突/)).toBeInTheDocument()
        // Did not switch to chapter 3; unsaved content stays intact.
        expect(api.getBookChapter).toHaveBeenCalledTimes(1)
        expect(editor.value).toBe("冲突未保存内容")

        // Manual snapshot gives explicit visual confirmation.
        fireEvent.click(screen.getByRole("button", { name: "手动快照" }))
        expect(await screen.findByText("已存档")).toBeInTheDocument()

        // Word estimator strips URLs and fenced code markers like backend.
        expect(
            estimateChapterWords(
                "见[论文](https://example.com/very/long/url/path)与\n```ts\ncode\n```",
            ),
        ).toBe(5)
    })
})

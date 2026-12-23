import * as React from "react"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import * as api from "@/lib/api"
import { BilingualBlockRow } from "@/components/reader/bilingual-block-row"
import { CitationDrawer } from "@/components/citation-drawer"
import { BookBinderSidebar } from "@/components/books/book-binder-sidebar"
import { ChapterEditorPane } from "@/components/books/chapter-editor-pane"
import {
    SendToBookModal,
    type SendToBookInitialSource,
} from "@/components/books/send-to-book-modal"
import type {
    BookRead,
    BookSourceRead,
    ChapterOutlineItem,
    ReaderBlockRead,
} from "@/lib/api"

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
    return {
        ...actual,
        getBooks: vi.fn(),
        getBookChapters: vi.fn(),
        createBookSource: vi.fn(),
        getBookSources: vi.fn(),
        deleteBookSource: vi.fn(),
        resolveZenKBCitation: vi.fn(),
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
    total_chapters: 2,
    total_word_count: 200,
}

const OUTLINE: ChapterOutlineItem[] = [
    {
        id: 1,
        book_id: 1,
        parent_id: null,
        chapter_key: "ch-01",
        node_kind: "chapter",
        order_index: 0,
        level: 1,
        title: "第一章 研究背景",
        status: "drafting",
        outline_brief: "细纲",
        word_count: 20,
        target_word_count: 3000,
        version: 3,
        children: [
            {
                id: 2,
                book_id: 1,
                parent_id: 1,
                chapter_key: "sec-01",
                node_kind: "section",
                order_index: 1,
                level: 2,
                title: "1.1 问题提出",
                status: "idea",
                outline_brief: null,
                word_count: 0,
                target_word_count: null,
                version: 1,
                children: [],
            },
        ],
    },
]

const SOURCES: BookSourceRead[] = [
    {
        id: 11,
        book_id: 1,
        chapter_id: 1,
        source_type: "zenkb_chunk",
        source_ref_id: "c1",
        citation_key: "zk-1",
        title: "证据一",
        excerpt: "本章的证据摘录",
        locator: { page_start: 12 },
        usage_role: "evidence",
        author_note: null,
    },
    {
        id: 12,
        book_id: 1,
        chapter_id: null,
        source_type: "manual_snippet",
        source_ref_id: null,
        citation_key: "src-12",
        title: "全书公共素材",
        excerpt: "适用于全书的摘录",
        locator: null,
        usage_role: "background",
        author_note: null,
    },
]

const BLOCK: ReaderBlockRead = {
    id: 101,
    reader_item_id: 1,
    chapter_id: 10,
    order_index: 2,
    block_type: "paragraph",
    source_text: "Original English text.",
    content_hash: "h1",
    translatable: true,
    locator: { page_start: 12, page_end: 12 },
    translation: {
        translated_text: "标准译文。",
        target_lang: "zh-CN",
        style: "standard",
        provider: "openai_compatible",
        model_name: "qwen",
        is_user_edited: false,
    },
}

const INITIAL_SOURCE: SendToBookInitialSource = {
    source_type: "reader_block",
    source_ref_id: "blk-101",
    title: "第 3 段",
    excerpt: "Original English text.\n\n标准译文。",
    locator: { page_start: 12 },
}

beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(api.getBooks).mockResolvedValue({ items: [BOOK], total: 1 })
    vi.mocked(api.getBookChapters).mockResolvedValue(OUTLINE)
    vi.mocked(api.createBookSource).mockResolvedValue(SOURCES[0])
    vi.mocked(api.getBookSources).mockResolvedValue(SOURCES)
    vi.mocked(api.deleteBookSource).mockResolvedValue({
        message: "deleted",
        source_id: 11,
    })
})

describe("M3 cross-module ingest", () => {
    it("loads books and chapters, then posts the chosen source fields", async () => {
        const onClose = vi.fn()
        const onSaved = vi.fn()
        render(
            <SendToBookModal
                open
                searchSpaceId={5}
                initialSource={INITIAL_SOURCE}
                onClose={onClose}
                onSaved={onSaved}
            />,
        )

        const bookSelect = await screen.findByLabelText("选择书目")
        await waitFor(() => expect(api.getBookChapters).toHaveBeenCalledWith(1))
        expect(bookSelect).toHaveValue("1")
        expect(screen.getByLabelText("素材摘录")).toHaveValue(
            "Original English text.\n\n标准译文。",
        )

        fireEvent.change(screen.getByLabelText("选择章节"), {
            target: { value: "1" },
        })
        fireEvent.change(screen.getByLabelText("素材用途"), {
            target: { value: "quote" },
        })
        fireEvent.change(screen.getByLabelText("作者批注"), {
            target: { value: "作为引文" },
        })
        fireEvent.click(screen.getByRole("button", { name: "加入素材" }))

        await waitFor(() => expect(api.createBookSource).toHaveBeenCalledTimes(1))
        expect(vi.mocked(api.createBookSource).mock.calls[0]).toEqual([
            1,
            expect.objectContaining({
                chapter_id: 1,
                source_type: "reader_block",
                source_ref_id: "blk-101",
                title: "第 3 段",
                excerpt: "Original English text.\n\n标准译文。",
                locator: { page_start: 12 },
                usage_role: "quote",
                author_note: "作为引文",
            }),
        ])
        await waitFor(() => expect(onSaved).toHaveBeenCalled())
        expect(onClose).toHaveBeenCalled()
    })

    it("lets a reader paragraph send itself to the book source library", () => {
        const onSendToBook = vi.fn()
        render(
            <BilingualBlockRow
                block={BLOCK}
                mode="side-by-side"
                targetLang="zh-CN"
                style="standard"
                onRetranslate={vi.fn()}
                onRetry={vi.fn()}
                onEditSaved={vi.fn()}
                onSendToBook={onSendToBook}
            />,
        )

        fireEvent.click(screen.getByRole("button", { name: "加入书稿素材" }))
        expect(onSendToBook).toHaveBeenCalledTimes(1)
        const [block, translation] = onSendToBook.mock.calls[0]
        expect(block).toBe(BLOCK)
        expect(translation?.translated_text).toBe("标准译文。")
        expect(block.locator.page_start).toBe(12)
    })

    it("saves a verified ZenKB citation with signature metadata prefilled", async () => {
        const entry = {
            source: "zenkb",
            chunk_id: "c1",
            document_id: "d1",
            title: "证据来源",
            reference: "signed-reference",
            locator: { page_start: 12 },
        }
        vi.mocked(api.resolveZenKBCitation).mockResolvedValue({
            collection_id: "col-1",
            document_id: "d1",
            revision_id: "rev-1",
            chunk_id: "c1",
            text: "弹性模量的定义。",
            locator: { page_start: 12 },
            request_id: "req-1",
        })

        function Harness() {
            const [initial, setInitial] =
                React.useState<SendToBookInitialSource | null>(null)
            return (
                <>
                    <CitationDrawer
                        citationId="zk-1"
                        citation={entry}
                        searchSpaceId={5}
                        onClose={vi.fn()}
                        onSaveToBook={setInitial}
                    />
                    <SendToBookModal
                        open={initial !== null}
                        searchSpaceId={5}
                        initialSource={initial ?? INITIAL_SOURCE}
                        onClose={() => setInitial(null)}
                    />
                </>
            )
        }

        render(<Harness />)
        expect(await screen.findByText("已验签 · 证据原文")).toBeInTheDocument()
        fireEvent.click(
            screen.getByRole("button", { name: "收藏到书稿素材" }),
        )

        expect(await screen.findByText("加入书稿素材")).toBeInTheDocument()
        expect(screen.getByLabelText("素材标题")).toHaveValue("证据来源")
        expect(screen.getByLabelText("素材摘录")).toHaveValue("弹性模量的定义。")
        expect(screen.getByText("引用键 zk-1")).toBeInTheDocument()
        expect(
            (screen.getByLabelText("作者批注") as HTMLInputElement).value,
        ).toContain("signed-reference")
    })

    it("shows chapter and book-wide sources and inserts a citation handle", async () => {
        const onInsert = vi.fn()
        render(
            <BookBinderSidebar
                book={BOOK}
                outline={OUTLINE}
                activeChapterId={1}
                collapsed={false}
                onToggleCollapsed={vi.fn()}
                onSelectChapter={vi.fn()}
                onCreateChapter={vi.fn()}
                onReorder={vi.fn()}
                onDeleteChapter={vi.fn()}
                onInsertSourceCitation={onInsert}
            />,
        )

        fireEvent.click(screen.getByRole("button", { name: "素材箱" }))
        expect(await screen.findByText("证据一")).toBeInTheDocument()
        expect(screen.getByText("全书公共素材")).toBeInTheDocument()
        expect(screen.getAllByText("本章").length).toBeGreaterThan(0)
        expect(screen.getByText("全书公共")).toBeInTheDocument()

        fireEvent.click(screen.getByRole("button", { name: "插入引用 证据一" }))
        expect(onInsert).toHaveBeenCalledWith(
            expect.objectContaining({ citation_key: "zk-1", id: 11 }),
        )
    })

    it("opens [@ completion and replaces the trigger with a citation handle", async () => {
        const onContentChange = vi.fn()
        render(
            <ChapterEditorPane
                title="第一章"
                onTitleChange={vi.fn()}
                content="开头 "
                onContentChange={onContentChange}
                viewMode="edit"
                status="drafting"
                onStatusChange={vi.fn()}
                targetWordCount={3000}
                onTargetWordCountChange={vi.fn()}
                outlineBrief="细纲"
                onOutlineBriefChange={vi.fn()}
                beats={[]}
                onBeatsChange={vi.fn()}
                beatsExpanded={false}
                onToggleBeats={vi.fn()}
                wordCount={8}
                citationCount={0}
                saving={false}
                sourceSuggestions={[
                    { citation_key: "zk-1", title: "证据一" },
                ]}
            />,
        )

        const editor = screen.getByLabelText("章节正文")
        fireEvent.change(editor, {
            target: { value: "开头 [@", selectionStart: 6, selectionEnd: 6 },
        })
        expect(await screen.findByRole("listbox")).toBeInTheDocument()
        fireEvent.click(screen.getByRole("option", { name: /证据一/ }))

        expect(onContentChange).toHaveBeenCalledWith("开头 [citation:zk-1]")
    })
})

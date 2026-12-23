import * as React from "react"
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
    return {
        ...actual,
        getBookEntities: vi.fn(),
        getBookMergedGlossary: vi.fn(),
        createBookEntity: vi.fn(),
        updateBookEntity: vi.fn(),
        deleteBookEntity: vi.fn(),
        updateBook: vi.fn(),
    }
})

import * as api from "@/lib/api"
import { BookBiblePanel } from "@/components/books/book-bible-panel"
import { StyleGuideModal } from "@/components/books/style-guide-modal"
import type { BookEntityRead, BookRead, MergedGlossaryTerm } from "@/lib/api/books"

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
    style_guide: { tone: "克制", forbidden_phrases: ["总而言之"] },
    source_scope: {},
    cover_config: {},
    linked_reader_item_id: null,
    total_chapters: 2,
    total_word_count: 400,
    created_at: null,
    updated_at: null,
}

const FICTION_BOOK: BookRead = {
    ...BOOK,
    id: 2,
    book_type: "fiction",
    title: "长夜将尽",
    style_guide: {},
}

const ENTITIES: BookEntityRead[] = [
    {
        id: 11,
        book_id: 1,
        entity_type: "glossary",
        name: "Elasticity",
        aliases: ["弹性模量"],
        summary: "材料刚度",
        attributes: { target_term: "弹性理论" },
        chapter_ids: [],
        is_always_inject: false,
        sort_order: 0,
        source_refs: [],
        created_at: null,
        updated_at: null,
    },
    {
        id: 12,
        book_id: 1,
        entity_type: "argument",
        name: "结构决定性质",
        aliases: [],
        summary: "全书核心论点",
        attributes: { claim: "结构决定性质" },
        chapter_ids: [],
        is_always_inject: true,
        sort_order: 0,
        source_refs: [],
        created_at: null,
        updated_at: null,
    },
]

const GLOSSARY: MergedGlossaryTerm[] = [
    {
        source_term: "Elasticity",
        target_term: "弹性理论",
        notes: null,
        scope: "book",
        entity_id: 11,
        overrides_space: true,
    },
    {
        source_term: "Finite Element",
        target_term: "有限元",
        notes: null,
        scope: "space",
        entity_id: null,
        overrides_space: false,
    },
]

beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(api.getBookEntities).mockResolvedValue(ENTITIES)
    vi.mocked(api.getBookMergedGlossary).mockResolvedValue(GLOSSARY)
    vi.mocked(api.createBookEntity).mockResolvedValue(ENTITIES[0])
    vi.mocked(api.updateBookEntity).mockResolvedValue(ENTITIES[0])
    vi.mocked(api.deleteBookEntity).mockResolvedValue({ message: "deleted" })
    vi.mocked(api.updateBook).mockImplementation(async (_id, payload) => ({
        ...BOOK,
        ...payload,
        style_guide: (payload.style_guide as Record<string, unknown>) ?? {},
    }) as BookRead)
})

describe("BookBiblePanel", () => {
    it("shows nonfiction categories by default and fiction categories for novels", async () => {
        const { unmount } = render(
            <BookBiblePanel
                book={BOOK}
                onBookUpdated={() => {}}
                onOpenStyleGuide={() => {}}
            />,
        )
        await waitFor(() => expect(api.getBookEntities).toHaveBeenCalled())
        for (const label of ["术语表", "核心概念", "核心论点", "案例库"]) {
            expect(screen.getByRole("button", { name: label })).toBeInTheDocument()
        }
        expect(screen.queryByRole("button", { name: "人物卡" })).toBeNull()
        unmount()

        render(
            <BookBiblePanel
                book={FICTION_BOOK}
                onBookUpdated={() => {}}
                onOpenStyleGuide={() => {}}
            />,
        )
        for (const label of ["人物卡", "世界观规则", "时间线", "地点", "组织/势力"]) {
            expect(screen.getByRole("button", { name: label })).toBeInTheDocument()
        }
        expect(screen.queryByRole("button", { name: "术语表" })).toBeNull()
    })

    it("persists custom dimensions into style_guide.enabled_entity_types", async () => {
        const onBookUpdated = vi.fn()
        render(
            <BookBiblePanel
                book={BOOK}
                onBookUpdated={onBookUpdated}
                onOpenStyleGuide={() => {}}
            />,
        )
        await waitFor(() => expect(api.getBookEntities).toHaveBeenCalled())

        fireEvent.click(screen.getByRole("button", { name: "自定义维度" }))
        const dialog = await screen.findByRole("dialog", {
            name: "自定义真相库维度",
        })
        fireEvent.click(within(dialog).getByRole("button", { name: "人物卡" }))
        await waitFor(() => expect(api.updateBook).toHaveBeenCalled())
        fireEvent.click(within(dialog).getByRole("button", { name: "时间线" }))
        await waitFor(() => expect(api.updateBook).toHaveBeenCalledTimes(2))

        const payloads = vi.mocked(api.updateBook).mock.calls.map(
            ([, payload]) => payload,
        )
        const enabled = payloads.map(
            (payload) =>
                (payload.style_guide as { enabled_entity_types?: string[] })
                    .enabled_entity_types ?? [],
        )
        expect(enabled[0]).toContain("character")
        expect(enabled[1]).toContain("character")
        expect(enabled[1]).toContain("timeline")
        await waitFor(() => expect(onBookUpdated).toHaveBeenCalledTimes(2))
    })

    it("creates, edits and deletes entities with aliases and forced injection", async () => {
        render(
            <BookBiblePanel
                book={BOOK}
                onBookUpdated={() => {}}
                onOpenStyleGuide={() => {}}
            />,
        )
        await waitFor(() =>
            expect(screen.getByText("Elasticity")).toBeInTheDocument(),
        )
        fireEvent.click(screen.getByRole("button", { name: "核心论点" }))
        await waitFor(() =>
            expect(screen.getByText("结构决定性质")).toBeInTheDocument(),
        )

        fireEvent.click(screen.getByRole("button", { name: "新增实体" }))
        const createDialog = await screen.findByRole("dialog", {
            name: "新增实体",
        })
        fireEvent.change(within(createDialog).getByLabelText("实体名称"), {
            target: { value: "证据优先" },
        })
        fireEvent.change(within(createDialog).getByLabelText("别名"), {
            target: { value: "证据主义、Evidence First" },
        })
        fireEvent.change(within(createDialog).getByLabelText("主张"), {
            target: { value: "先证据后判断" },
        })
        fireEvent.click(within(createDialog).getByLabelText("强制注入"))
        fireEvent.click(within(createDialog).getByRole("button", { name: "保存" }))

        await waitFor(() => expect(api.createBookEntity).toHaveBeenCalled())
        const [, createPayload] = vi.mocked(api.createBookEntity).mock.calls[0]
        expect(createPayload.entity_type).toBe("argument")
        expect(createPayload.name).toBe("证据优先")
        expect(createPayload.aliases).toEqual(["证据主义", "Evidence First"])
        expect(createPayload.is_always_inject).toBe(true)
        expect(createPayload.attributes).toEqual({ claim: "先证据后判断" })

        fireEvent.click(
            screen.getByRole("button", { name: "编辑 结构决定性质" }),
        )
        const editDialog = await screen.findByRole("dialog", { name: "编辑实体" })
        fireEvent.change(within(editDialog).getByLabelText("实体名称"), {
            target: { value: "结构决定性质（修订）" },
        })
        fireEvent.click(within(editDialog).getByRole("button", { name: "保存" }))
        await waitFor(() => expect(api.updateBookEntity).toHaveBeenCalled())
        expect(vi.mocked(api.updateBookEntity).mock.calls[0][1]).toBe(12)

        fireEvent.click(
            screen.getByRole("button", { name: "删除 结构决定性质" }),
        )
        await waitFor(() => expect(api.deleteBookEntity).toHaveBeenCalled())
        expect(vi.mocked(api.deleteBookEntity).mock.calls[0][1]).toBe(12)
    })

    it("shows space-inherited glossary terms and supports one-click book override", async () => {
        render(
            <BookBiblePanel
                book={BOOK}
                onBookUpdated={() => {}}
                onOpenStyleGuide={() => {}}
            />,
        )
        await waitFor(() =>
            expect(screen.getByText("Elasticity")).toBeInTheDocument(),
        )
        expect(screen.getByText("→ 弹性理论")).toBeInTheDocument()
        expect(
            screen.getByText("Finite Element → 有限元"),
        ).toBeInTheDocument()
        expect(screen.getByText("空间继承")).toBeInTheDocument()

        fireEvent.click(
            screen.getByRole("button", { name: "本书覆盖 Finite Element" }),
        )
        await waitFor(() => expect(api.createBookEntity).toHaveBeenCalled())
        const [, payload] = vi.mocked(api.createBookEntity).mock.calls[0]
        expect(payload.entity_type).toBe("glossary")
        expect(payload.name).toBe("Finite Element")
        expect(payload.attributes).toEqual({ target_term: "有限元" })
    })
})

describe("StyleGuideModal", () => {
    it("adds and removes forbidden phrases and saves tone changes", async () => {
        const onSaved = vi.fn()
        const onClose = vi.fn()
        render(
            <StyleGuideModal
                book={BOOK}
                open
                onClose={onClose}
                onSaved={onSaved}
            />,
        )
        const dialog = await screen.findByRole("dialog", { name: "文风指南" })
        expect(within(dialog).getByText("总而言之")).toBeInTheDocument()

        fireEvent.change(within(dialog).getByLabelText("禁用词"), {
            target: { value: "值得注意的是" },
        })
        fireEvent.click(within(dialog).getByRole("button", { name: "添加" }))
        expect(within(dialog).getByText("值得注意的是")).toBeInTheDocument()

        fireEvent.click(
            within(dialog).getByRole("button", { name: "移除禁用词 总而言之" }),
        )
        expect(within(dialog).queryByText("总而言之")).toBeNull()

        fireEvent.change(within(dialog).getByLabelText("视角"), {
            target: { value: "第三人称客观" },
        })
        fireEvent.change(within(dialog).getByLabelText("语气"), {
            target: { value: "克制而具体" },
        })
        fireEvent.change(within(dialog).getByLabelText("样例段落（AI 模仿此语感）"), {
            target: { value: "先给判断，再给反例。" },
        })
        fireEvent.change(within(dialog).getByLabelText("自定义指令"), {
            target: { value: "每节不超过 1200 字。" },
        })
        fireEvent.click(
            within(dialog).getByRole("button", { name: "保存文风指南" }),
        )

        await waitFor(() => expect(api.updateBook).toHaveBeenCalled())
        const [, payload] = vi.mocked(api.updateBook).mock.calls[0]
        const style = payload.style_guide as {
            pov?: string
            tone?: string
            sample_prose?: string
            custom_instructions?: string
            forbidden_phrases?: string[]
        }
        expect(style.pov).toBe("第三人称客观")
        expect(style.tone).toBe("克制而具体")
        expect(style.sample_prose).toBe("先给判断，再给反例。")
        expect(style.custom_instructions).toBe("每节不超过 1200 字。")
        expect(style.forbidden_phrases).toEqual(["值得注意的是"])
        await waitFor(() => expect(onSaved).toHaveBeenCalled())
        expect(onClose).toHaveBeenCalled()
    })
})

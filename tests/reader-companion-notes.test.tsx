import * as React from "react"
import { render, waitFor } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"
import { CompanionNotesTab } from "@/components/reader/companion/companion-notes-tab"
import type { BlockNoteBlock, ReaderItem } from "@/lib/api"

const getNotesMock = vi.fn()
const getEditorContentMock = vi.fn()
const saveEditorContentMock = vi.fn()

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
    return {
        ...actual,
        getNotes: (...args: unknown[]) => getNotesMock(...args),
        getEditorContent: (...args: unknown[]) => getEditorContentMock(...args),
        saveEditorContent: (...args: unknown[]) =>
            saveEditorContentMock(...args),
    }
})

const ITEM: ReaderItem = {
    id: 10,
    search_space_id: 5,
    source_type: "zenkb",
    source_id: "doc-1",
    title: "Elasticity",
    kind: "book",
    format: "pdf",
    source_lang: "en",
    parse_status: "ready",
    total_chapters: 3,
    total_blocks: 20,
}

describe("CompanionNotesTab incremental BlockNote persistence", () => {
    it("appends excerpt incrementally without destroying existing rich BlockNote blocks", async () => {
        const existingBlocks: BlockNoteBlock[] = [
            {
                type: "heading",
                content: [{ type: "text", text: "阅读笔记 · Elasticity", styles: {} }],
                children: [],
            },
            {
                type: "bulletListItem",
                content: [
                    {
                        type: "text",
                        text: "Key theorem",
                        styles: { bold: true },
                    },
                ],
                children: [],
            },
        ]

        getNotesMock.mockResolvedValue([
            {
                id: 77,
                title: "阅读笔记 · Elasticity",
                created_at: "2026-12-22T00:00:00Z",
            },
        ])
        getEditorContentMock.mockResolvedValue({
            document_id: 77,
            title: "阅读笔记 · Elasticity",
            document_type: "NOTE",
            blocknote_document: existingBlocks,
            updated_at: "2026-12-22T00:00:00Z",
        })
        saveEditorContentMock.mockResolvedValue({
            status: "saved",
            document_id: 77,
            message: "ok",
            updated_at: "2026-12-22T01:00:00Z",
        })

        const onConsumed = vi.fn()
        render(
            <CompanionNotesTab
                open={true}
                active={true}
                searchSpaceId={5}
                item={ITEM}
                pendingExcerpt={{
                    requestId: 1,
                    chapterTitle: "Chapter 1",
                    locationLabel: "P.12",
                    block: {
                        id: 501,
                        reader_item_id: 10,
                        chapter_id: 1,
                        order_index: 0,
                        block_type: "paragraph",
                        source_text: "Stress is proportional to strain.",
                        content_hash: "abc",
                        translatable: true,
                    },
                    translation: {
                        translated_text: "应力与应变成正比。",
                        target_lang: "zh-CN",
                        style: "academic",
                        provider: "openai_compatible",
                        model_name: "qwen",
                        is_user_edited: false,
                    },
                }}
                onPendingExcerptConsumed={onConsumed}
            />,
        )

        await waitFor(() => {
            expect(saveEditorContentMock).toHaveBeenCalledTimes(1)
        })

        const savedBlocks = saveEditorContentMock.mock.calls[0][2] as BlockNoteBlock[]
        expect(savedBlocks).toHaveLength(3)
        // Original heading and bold bulletListItem remain completely intact.
        expect(savedBlocks[0]).toEqual(existingBlocks[0])
        expect(savedBlocks[1]).toEqual(existingBlocks[1])
        expect(JSON.stringify(savedBlocks[2])).toContain(
            "Stress is proportional to strain.",
        )
        expect(JSON.stringify(savedBlocks[2])).toContain("应力与应变成正比。")
        expect(onConsumed).toHaveBeenCalledTimes(1)
    })
})

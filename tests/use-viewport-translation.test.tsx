import * as React from "react"
import { act, render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"
import type { ReaderBlockRead, TranslationStyle } from "@/lib/api"
import { useViewportTranslation } from "@/lib/use-viewport-translation"

const streamChapterTranslationMock = vi.fn()

vi.mock("@/lib/api", async () => {
    const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api")
    return {
        ...actual,
        streamChapterTranslation: (...args: unknown[]) =>
            streamChapterTranslationMock(...args),
    }
})

function makeBlock(
    id: number,
    overrides?: Partial<ReaderBlockRead>,
): ReaderBlockRead {
    return {
        id,
        reader_item_id: 1,
        chapter_id: 10,
        order_index: id - 1,
        block_type: "paragraph",
        source_text: `Source paragraph ${id}`,
        content_hash: `hash-${id}`,
        translatable: true,
        ...overrides,
    }
}

function Harness({
    blocks,
    targetLang,
    style,
    enabled = true,
}: {
    blocks: ReaderBlockRead[]
    targetLang: string
    style: TranslationStyle
    enabled?: boolean
}) {
    const scrollRef = React.useRef<HTMLDivElement | null>(null)
    const { translations, applyEditedTranslation } = useViewportTranslation({
        itemId: 1,
        chapterId: 10,
        blocks,
        enabled,
        targetLang,
        style,
        scrollContainerRef: scrollRef,
    })

    return (
        <div ref={scrollRef}>
            {blocks.map((block) => (
                <div
                    key={block.id}
                    data-block-id={block.id}
                    data-testid={`state-${block.id}`}
                >
                    {translations[block.id]?.status ?? "idle"}:
                    {translations[block.id]?.text ?? ""}
                </div>
            ))}
            <button
                type="button"
                onClick={() =>
                    applyEditedTranslation(1, {
                        translated_text: "人工校对译文",
                        target_lang: targetLang,
                        style,
                        provider: "user",
                        model_name: "manual",
                        is_user_edited: true,
                    })
                }
            >
                save-edit
            </button>
        </div>
    )
}

describe("useViewportTranslation", () => {
    it("hydrates only translations matching targetLang and style (no cross-style flash)", () => {
        const blocks = [
            makeBlock(1, {
                translation: {
                    translated_text: "标准中文译文",
                    target_lang: "zh-CN",
                    style: "standard",
                    provider: "openai_compatible",
                    model_name: "qwen",
                    is_user_edited: false,
                },
            }),
        ]

        const { rerender } = render(
            <Harness blocks={blocks} targetLang="zh-CN" style="standard" />,
        )
        expect(screen.getByTestId("state-1")).toHaveTextContent(
            "done:标准中文译文",
        )

        // Switching style while parent blocks still hold the old "standard"
        // translation must clear immediately instead of flashing old text.
        rerender(
            <Harness blocks={blocks} targetLang="zh-CN" style="academic" />,
        )
        expect(screen.getByTestId("state-1")).toHaveTextContent("idle:")
    })

    it("locks edited translation via applyEditedTranslation", () => {
        const blocks = [makeBlock(1)]
        render(
            <Harness
                blocks={blocks}
                targetLang="zh-CN"
                style="standard"
                enabled={false}
            />,
        )
        act(() => {
            screen.getByText("save-edit").click()
        })
        expect(screen.getByTestId("state-1")).toHaveTextContent(
            "done:人工校对译文",
        )
    })
})

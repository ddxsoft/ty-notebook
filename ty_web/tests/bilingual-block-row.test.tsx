import * as React from "react"
import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"
import { BilingualBlockRow } from "@/components/reader/bilingual-block-row"
import type { ReaderBlockRead } from "@/lib/api"

const baseBlock: ReaderBlockRead = {
    id: 101,
    reader_item_id: 1,
    chapter_id: 10,
    order_index: 0,
    block_type: "paragraph",
    source_text: "Original English text.",
    content_hash: "h1",
    translatable: true,
    translation: {
        translated_text: "标准译文。",
        target_lang: "zh-CN",
        style: "standard",
        provider: "openai_compatible",
        model_name: "qwen",
        is_user_edited: false,
    },
}

describe("BilingualBlockRow", () => {
    it("ignores mismatched language/style block.translation when switching style", () => {
        render(
            <BilingualBlockRow
                block={baseBlock}
                mode="side-by-side"
                targetLang="zh-CN"
                style="academic"
                onRetranslate={vi.fn()}
                onRetry={vi.fn()}
                onEditSaved={vi.fn()}
            />,
        )
        expect(screen.getByText("Original English text.")).toBeInTheDocument()
        expect(screen.queryByText("标准译文。")).not.toBeInTheDocument()
        expect(screen.getByText("等待进入视口后翻译…")).toBeInTheDocument()
    })

    it("keeps non-translatable code blocks as original in translation-only mode", () => {
        const codeBlock: ReaderBlockRead = {
            ...baseBlock,
            id: 102,
            block_type: "code",
            source_text: "```python\nx = 42\n```",
            translatable: false,
            translation: null,
        }
        render(
            <BilingualBlockRow
                block={codeBlock}
                mode="translation-only"
                targetLang="zh-CN"
                style="standard"
                onRetranslate={vi.fn()}
                onRetry={vi.fn()}
                onEditSaved={vi.fn()}
            />,
        )
        expect(screen.getByText("x = 42")).toBeInTheDocument()
    })
})

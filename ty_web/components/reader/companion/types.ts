import type {
    BlockNoteBlock,
    BlockTranslationRead,
    ReaderBlockRead,
} from "@/lib/api"

export type CompanionTab = "ai" | "notes" | "terms"
export type GlossaryScope = "book" | "global"

export interface CompanionPendingAsk {
    requestId: number
    block: ReaderBlockRead
    translation?: BlockTranslationRead
    chapterTitle: string
    locationLabel: string | null
}

export interface CompanionPendingExcerpt {
    requestId: number
    block: ReaderBlockRead
    translation?: BlockTranslationRead
    chapterTitle: string
    locationLabel: string | null
}

export function buildNoteBlock(text: string): BlockNoteBlock {
    return {
        type: "paragraph",
        content: text
            ? [
                  {
                      type: "text",
                      text,
                      styles: {},
                  },
              ]
            : [],
        children: [],
    }
}

export function blocknoteToText(
    blocks: BlockNoteBlock[] | null | undefined,
): string {
    if (!blocks || !Array.isArray(blocks)) return ""
    const lines: string[] = []

    const flattenBlock = (block: BlockNoteBlock): string => {
        const parts: string[] = []
        const content = Array.isArray(block?.content) ? block.content : []
        content.forEach((item) => {
            if (typeof item === "string") {
                parts.push(item)
            } else if (item && typeof item.text === "string") {
                parts.push(item.text)
            }
        })
        const line = parts.join("").trim()
        const childLines: string[] = []
        const children = Array.isArray(block?.children) ? block.children : []
        children.forEach((child) => {
            const childText = flattenBlock(child)
            if (childText) childLines.push(childText)
        })
        if (childLines.length > 0) {
            return line
                ? [line, ...childLines].join("\n")
                : childLines.join("\n")
        }
        return line
    }

    blocks.forEach((block) => {
        const line = flattenBlock(block)
        if (line) lines.push(line)
    })
    return lines.join("\n")
}

export function textToNoteBlocknote(
    title: string,
    body: string,
): BlockNoteBlock[] {
    const blocks: BlockNoteBlock[] = []
    const safeTitle = title.trim()
    if (safeTitle) {
        blocks.push(buildNoteBlock(safeTitle))
    }
    const paragraphs = body
        .split(/\n{2,}/)
        .map((part) => part.trim())
        .filter(Boolean)
    if (paragraphs.length === 0 && blocks.length === 0) {
        blocks.push(buildNoteBlock(""))
    } else {
        paragraphs.forEach((paragraph) => {
            blocks.push(buildNoteBlock(paragraph))
        })
    }
    return blocks
}

function quoteLines(text: string): string[] {
    return text
        .trim()
        .split(/\r?\n/)
        .map((line) => (line.trim() ? `> ${line}` : ">"))
}

export function formatExcerptMarkdown(
    excerpt: CompanionPendingExcerpt,
    bookTitle: string,
): string {
    const lines = [...quoteLines(excerpt.block.source_text)]
    const translated = excerpt.translation?.translated_text?.trim()
    if (translated) {
        lines.push(">", ...quoteLines(translated))
    }
    const location = excerpt.locationLabel
        ? `（${excerpt.locationLabel}）`
        : ""
    lines.push(
        `> —— 摘自《${bookTitle}》· ${excerpt.chapterTitle}${location}`,
    )
    return lines.join("\n")
}

export function errorMessage(error: unknown, fallback: string): string {
    return error instanceof Error && error.message ? error.message : fallback
}

export function formatTimestamp(value?: string | null): string | null {
    if (!value) return null
    const parsed = new Date(value)
    return Number.isNaN(parsed.getTime()) ? null : parsed.toLocaleString()
}

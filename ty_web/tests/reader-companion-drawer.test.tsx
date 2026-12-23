import { fireEvent, render, screen } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { ReaderCompanionDrawer } from "@/components/reader/reader-companion-drawer"
import type { ReaderItem } from "@/lib/api"

vi.mock("@/components/reader/companion/companion-ai-tab", () => ({
    CompanionAiTab: () => null,
}))
vi.mock("@/components/reader/companion/companion-notes-tab", () => ({
    CompanionNotesTab: () => null,
}))
vi.mock("@/components/reader/companion/companion-terms-tab", () => ({
    CompanionTermsTab: () => null,
}))
vi.mock("@/components/citation-drawer", () => ({
    CitationDrawer: () => null,
}))

const sampleItem: ReaderItem = {
    id: 1,
    search_space_id: 1,
    source_type: "local_document",
    source_id: "1",
    title: "测试书籍",
    kind: "book",
    format: "markdown",
    source_lang: "zh",
    parse_status: "ready",
    total_chapters: 3,
    total_blocks: 10,
}

describe("ReaderCompanionDrawer resizable width", () => {
    beforeEach(() => {
        window.localStorage.clear()
        if (typeof window.PointerEvent === "undefined") {
            Object.defineProperty(window, "PointerEvent", {
                configurable: true,
                writable: true,
                value: window.MouseEvent,
            })
        }
        Object.defineProperty(window, "innerWidth", {
            configurable: true,
            writable: true,
            value: 1440,
        })
    })

    it("resizes via pointer drag, keyboard arrows, double-click reset, and persists to localStorage", () => {
        render(
            <ReaderCompanionDrawer
                open
                onClose={vi.fn()}
                searchSpaceId={1}
                item={sampleItem}
                activeTab="ai"
                onTabChange={vi.fn()}
                pendingAsk={null}
                pendingExcerpt={null}
                onPendingAskConsumed={vi.fn()}
                onPendingExcerptConsumed={vi.fn()}
            />,
        )

        const aside = screen.getByRole("complementary", { name: "阅读伴读" })
        const handle = screen.getByRole("separator", {
            name: "调整阅读伴读宽度",
        })

        expect(aside).toHaveStyle({ width: "360px" })

        // Dragging left by 100px widens the companion drawer to 460px.
        fireEvent.pointerDown(handle, { button: 0, clientX: 1000 })
        fireEvent.pointerMove(window, { clientX: 900 })
        fireEvent.pointerUp(window)

        expect(aside).toHaveStyle({ width: "460px" })
        expect(window.localStorage.getItem("ty:reader-companion-width")).toBe(
            "460",
        )

        // Keyboard ArrowRight narrows the drawer by 24px (expands reading area).
        fireEvent.keyDown(handle, { key: "ArrowRight" })
        expect(aside).toHaveStyle({ width: "436px" })

        // Double-click resets to default 360px.
        fireEvent.doubleClick(handle)
        expect(aside).toHaveStyle({ width: "360px" })
        expect(window.localStorage.getItem("ty:reader-companion-width")).toBe(
            "360",
        )
    })
})

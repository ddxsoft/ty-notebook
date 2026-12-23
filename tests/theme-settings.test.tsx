import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { TopBar } from "@/components/top-bar"

vi.mock("next/navigation", () => ({
    usePathname: () => "/",
}))
vi.mock("@/components/zenkb-space-settings", () => ({
    ZenKBSpaceSettings: () => <div data-testid="zenkb-settings" />,
}))
vi.mock("@/lib/api", () => ({
    getTranslationStatus: vi.fn().mockResolvedValue({
        enabled: true,
        ready: true,
        provider: "openai_compatible",
        model_name: "test-model",
    }),
    getWritingStatus: vi.fn().mockResolvedValue({
        enabled: true,
        ai_enabled: true,
        export_enabled: true,
        writing_model: "test-writer",
        temperature: 0.4,
        max_snapshots_per_chapter: 50,
        export_formats: ["markdown_zip"],
    }),
}))

describe("TopBar theme display settings", () => {
    beforeEach(() => {
        window.localStorage.clear()
        document.documentElement.dataset.theme = "paper"
        document.documentElement.classList.remove("dark")
    })

    it("switches between all three themes and persists selection", async () => {
        render(
            <TopBar
                searchSpaces={[]}
                activeSpaceId={1}
                onSelectSpace={vi.fn()}
                onCreateSpace={vi.fn()}
                searchQuery=""
                onSearchQueryChange={vi.fn()}
            />,
        )

        fireEvent.click(screen.getByRole("button", { name: "设置" }))
        // Let the translation/writing engine status requests settle inside act().
        await waitFor(() =>
            expect(screen.getByText("书籍写作引擎")).toBeInTheDocument(),
        )
        await waitFor(() =>
            expect(screen.getByText("已启用")).toBeInTheDocument(),
        )

        const paperBtn = screen.getByRole("button", { name: /宣纸暖白/ })
        const celadonBtn = screen.getByRole("button", { name: /青瓷护眼/ })
        const inkBtn = screen.getByRole("button", { name: /墨玉深色/ })

        expect(paperBtn).toHaveAttribute("aria-pressed", "true")

        fireEvent.click(celadonBtn)
        expect(document.documentElement.dataset.theme).toBe("celadon")
        expect(document.documentElement.classList.contains("dark")).toBe(false)
        expect(window.localStorage.getItem("ty:app-theme")).toBe("celadon")

        fireEvent.click(inkBtn)
        expect(document.documentElement.dataset.theme).toBe("ink")
        expect(document.documentElement.classList.contains("dark")).toBe(true)
        expect(window.localStorage.getItem("ty:app-theme")).toBe("ink")
    })
})

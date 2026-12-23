import { fireEvent, render, screen } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { HomeShell } from "@/components/home-shell"

vi.mock("@/components/app-shell", () => ({
    AppShell: ({
        children,
    }: {
        children: (props: {
            searchSpaces: unknown[]
            activeSpaceId: number | null
            setActiveSpaceId: (id: number) => void
            searchQuery: string
            setSearchQuery: (value: string) => void
        }) => React.ReactNode
    }) => (
        <div>
            {children({
                searchSpaces: [],
                activeSpaceId: 1,
                setActiveSpaceId: vi.fn(),
                searchQuery: "",
                setSearchQuery: vi.fn(),
            })}
        </div>
    ),
}))
vi.mock("@/components/source-panel", () => ({
    SourcePanel: () => <div data-testid="source-panel" />,
}))
vi.mock("@/components/chat-panel", () => ({
    ChatPanel: () => <div data-testid="chat-panel" />,
}))
vi.mock("@/components/notes-panel", () => ({
    NotesPanel: () => <div data-testid="notes-panel" />,
}))

describe("HomeShell resizable notes panel", () => {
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
            value: 1600,
        })
    })

    it("resizes notes card via pointer drag, keyboard arrows, double-click reset, and persists to localStorage", () => {
        render(<HomeShell />)

        const aside = screen.getByRole("complementary", { name: "笔记面板" })
        const handle = screen.getByRole("separator", {
            name: "调整笔记面板宽度",
        })

        expect(aside).toHaveStyle({ width: "360px" })

        // Dragging left by 120px widens the notes card to 480px.
        fireEvent.pointerDown(handle, { button: 0, clientX: 1100 })
        fireEvent.pointerMove(window, { clientX: 980 })
        fireEvent.pointerUp(window)

        expect(aside).toHaveStyle({ width: "480px" })
        expect(window.localStorage.getItem("ty:home-notes-width")).toBe("480")

        // Keyboard ArrowRight narrows the notes card by 24px.
        fireEvent.keyDown(handle, { key: "ArrowRight" })
        expect(aside).toHaveStyle({ width: "456px" })

        // Double-click resets to default 360px.
        fireEvent.doubleClick(handle)
        expect(aside).toHaveStyle({ width: "360px" })
        expect(window.localStorage.getItem("ty:home-notes-width")).toBe("360")
    })
})

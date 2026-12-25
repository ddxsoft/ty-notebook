import { act, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import { TopBar } from "@/components/top-bar"

vi.mock("next/navigation", () => ({ usePathname: () => "/" }))
vi.mock("@/components/zenkb-space-settings", () => ({ ZenKBSpaceSettings: () => null }))
vi.mock("@/components/capabilities", () => ({
    useTeamManagement: () => false,
    useCapabilities: () => ({ features: { task_center: true } }),
}))

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

const bar = (id: number) => <TopBar activeSpaceId={id} searchSpaces={[]} searchQuery=""
    onSearchQueryChange={vi.fn()} onSelectSpace={vi.fn()} onCreateSpace={vi.fn()} />

const response = (running: number, pending = 0) => Response.json({
    profile: "local", items: [], summary: { running, pending_reconcile: pending, queued: 0, failed_recent: 0 },
})
const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })

it("prioritizes pending, pauses when idle, refreshes open drawers and stops on 401", async () => {
    vi.useFakeTimers()
    const fetcher = vi.fn().mockResolvedValueOnce(response(1)).mockResolvedValueOnce(response(0, 2))
        .mockResolvedValueOnce(response(0, 2)).mockResolvedValueOnce(new Response(null, {status: 401}))
    vi.stubGlobal("fetch", fetcher)
    render(bar(4))
    await tick(0)
    expect(screen.getByText("1")).toBeTruthy()
    await tick(4000)
    expect(screen.getByText("2").className).toContain("amber")
    await tick(12000)
    expect(fetcher).toHaveBeenCalledTimes(2)
    fireEvent.click(screen.getByRole("button", {name: "任务中心"}))
    await tick(0)
    expect(screen.getByRole("dialog", {name:"任务中心"})).toBeTruthy()
    await tick(4000)
    await tick(12000)
    expect(fetcher).toHaveBeenCalledTimes(4)
})

it("discards a late response from the previous space", async () => {
    let finish!: (value: Response) => void
    const fetcher = vi.fn().mockReturnValueOnce(new Promise<Response>(resolve => { finish = resolve }))
        .mockResolvedValueOnce(response(0, 3))
    vi.stubGlobal("fetch", fetcher)
    const view = render(bar(1))
    view.rerender(bar(2))
    await screen.findByText("3")
    await act(async () => finish(response(0, 8)))
    expect(screen.queryByText("8")).toBeNull()
    expect(fetcher.mock.calls[1][0]).toContain("search_space_id=2")
})

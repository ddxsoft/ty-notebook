import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { PodcastsPanel } from "@/components/podcasts-panel"

const getPodcastsMock = vi.fn()
const activeTask = vi.fn().mockResolvedValue(null)
const fetchPodcastAudioBlobMock = vi.fn()
const deletePodcastMock = vi.fn()

vi.mock("@/lib/api", () => ({
    getActivePodcastTask: (...args: unknown[]) => activeTask(...args),
    getPodcasts: (...args: unknown[]) => getPodcastsMock(...args),
    fetchPodcastAudioBlob: (...args: unknown[]) =>
        fetchPodcastAudioBlobMock(...args),
    deletePodcast: (...args: unknown[]) => deletePodcastMock(...args),
}))

describe("PodcastsPanel authenticated audio playback", () => {
    const createObjectURLMock = vi.fn()
    const revokeObjectURLMock = vi.fn()

    beforeEach(() => {
        vi.clearAllMocks()
        createObjectURLMock.mockReturnValue("blob:podcast-audio-1")
        Object.defineProperty(URL, "createObjectURL", {
            configurable: true,
            writable: true,
            value: createObjectURLMock,
        })
        Object.defineProperty(URL, "revokeObjectURL", {
            configurable: true,
            writable: true,
            value: revokeObjectURLMock,
        })
    })

    it("fetches podcast audio via authenticated blob API and binds blob URL to audio element", async () => {
        getPodcastsMock.mockResolvedValue([
            {
                id: 1,
                title: "手工验证播客",
                file_location: "podcasts/test.mp3",
                search_space_id: 1,
                created_at: "2026-12-22T12:00:00Z",
            },
        ])
        fetchPodcastAudioBlobMock.mockResolvedValue(
            new Blob(["mp3-bytes"], { type: "audio/mpeg" }),
        )

        const { container, unmount } = render(
            <PodcastsPanel searchSpaceId={1} />,
        )

        await waitFor(() => {
            expect(fetchPodcastAudioBlobMock).toHaveBeenCalledWith(
                1,
                expect.any(AbortSignal),
            )
        })

        const audio = await waitFor(() => {
            const el = container.querySelector("audio")
            expect(el).not.toBeNull()
            return el!
        })
        expect(audio.getAttribute("src")).toBe("blob:podcast-audio-1")
        expect(screen.getAllByText("手工验证播客").length).toBeGreaterThan(0)

        unmount()
        expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:podcast-audio-1")
    })

    it("surfaces a stuck placeholder as 待核对 instead of an endless 处理中", async () => {
        const stale = new Date(Date.now() - 45 * 60_000).toISOString()
        getPodcastsMock.mockResolvedValue([
            {
                id: 2,
                title: "卡住的播客",
                file_location: "",
                search_space_id: 1,
                created_at: stale,
            },
            {
                id: 3,
                title: "刚提交的播客",
                file_location: "",
                search_space_id: 1,
                created_at: new Date().toISOString(),
            },
        ])

        render(<PodcastsPanel searchSpaceId={1} />)

        expect(await screen.findByText("待核对")).toBeTruthy()
        expect(await screen.findByText("生成结果未能确认，可刷新状态或在对话中重新生成。")).toBeTruthy()
        expect(screen.getAllByText("处理中").length).toBeGreaterThan(0)
    })

    it("shows a reconciliation hint without paid retry when the server denies it", async () => {
        getPodcastsMock.mockResolvedValue([])
        activeTask.mockResolvedValueOnce({
            task_id: "denied-task",
            status: "pending_reconcile",
            can_retry_paid: false,
        })

        render(<PodcastsPanel searchSpaceId={1} />)

        expect(await screen.findByText("播客任务待核对。")).toBeInTheDocument()
        expect(
            screen.queryByRole("button", { name: "确认后重试" }),
        ).toBeNull()
    })
})


it("confirms only once without a placeholder and rechecks stale podcast state", async () => {
    getPodcastsMock.mockResolvedValue([])
    activeTask.mockResolvedValueOnce({task_id:"a",status:"pending_reconcile",can_retry_paid:true})
    const confirm = vi.spyOn(window,"confirm").mockReturnValueOnce(false).mockReturnValue(true)
    const post = vi.spyOn(globalThis,"fetch").mockResolvedValue(new Response(null,{status:409}))
    try {
        render(<PodcastsPanel searchSpaceId={1} />)
        const retry = await screen.findByRole("button",{name:"确认后重试"})
        fireEvent.click(retry)
        expect(post).not.toHaveBeenCalled()
        fireEvent.click(retry)
        expect(post).toHaveBeenCalledTimes(1)
        expect(post.mock.calls[0][0]).toBe("/api/backend/podcasts/task/a/retry?confirm_duplicate_cost=true")
        await waitFor(() => expect(screen.queryByText("确认后重试")).toBeNull())
        expect(activeTask).toHaveBeenCalledTimes(2)
    } finally {
        confirm.mockRestore()
        post.mockRestore()
    }
})

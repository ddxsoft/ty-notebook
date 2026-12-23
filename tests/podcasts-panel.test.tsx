import { render, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { PodcastsPanel } from "@/components/podcasts-panel"

const getPodcastsMock = vi.fn()
const fetchPodcastAudioBlobMock = vi.fn()
const deletePodcastMock = vi.fn()

vi.mock("@/lib/api", () => ({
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
})

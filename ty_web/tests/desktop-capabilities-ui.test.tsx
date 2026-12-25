import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { PodcastsPanel } from "@/components/podcasts-panel"
import { BookExportPanel } from "@/components/books/book-export-panel"

const capabilities = vi.hoisted(() => ({
    profile: "local" as "local" | "server",
    features: { settings_editable: true, maintenance_actions: true },
}))

vi.mock("@/components/capabilities", () => ({
    useCapabilities: () => capabilities,
}))

vi.mock("@/components/paid-retry", () => ({
    PaidRetry: () => null,
}))

const mockGetPodcasts = vi.hoisted(() => vi.fn())
const mockGetActivePodcastTask = vi.hoisted(() => vi.fn())
const mockGetBookJobs = vi.hoisted(() => vi.fn())

vi.mock("@/lib/api", () => ({
    getPodcasts: mockGetPodcasts,
    getActivePodcastTask: mockGetActivePodcastTask,
    deletePodcast: vi.fn(),
    fetchPodcastAudioBlob: vi.fn(),
    getBookJobs: mockGetBookJobs,
    createBookJob: vi.fn(),
    downloadBookExport: vi.fn(),
    publishBookToReader: vi.fn(),
    updateBook: vi.fn(),
}))

beforeEach(() => {
    mockGetPodcasts.mockResolvedValue([])
    mockGetActivePodcastTask.mockResolvedValue(null)
    mockGetBookJobs.mockResolvedValue([])
})

afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    capabilities.profile = "local"
    capabilities.features = { settings_editable: true, maintenance_actions: true }
})

describe("Desktop optional capability notices", () => {
    it("shows cloud TTS setup prompt in PodcastsPanel when tts is not ready in Local mode", async () => {
        vi.stubGlobal(
            "fetch",
            vi.fn(async (url: string) => {
                if (url.endsWith("/system/runtime")) {
                    return Response.json({
                        profile: "local",
                        version: "0.8.0",
                        desktop_mode: true,
                        search_mode: "fts",
                        features: {},
                        optional_capabilities: {
                            pdf_export: { available: true, provider: "edge" },
                            docx_export: { available: true },
                            ffmpeg: { available: false, source: "none", managed: false },
                            tts: { service: null, mode: "unconfigured", ready: false, output_format: "wav" },
                            local_ml: { available: false },
                        },
                    })
                }
                return Response.json({})
            }),
        )

        render(<PodcastsPanel searchSpaceId={1} />)
        expect(await screen.findByText(/未配置云端语音合成/)).toBeInTheDocument()
        expect(screen.getByText(/openai\/tts-1/)).toBeInTheDocument()
    })

    it("shows WAV notice and one-click FFmpeg download button when cloud TTS is ready without FFmpeg", async () => {
        let ffmpegInstalled = false
        const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
            if (url.endsWith("/tools/ffmpeg/install") && init?.method === "POST") {
                ffmpegInstalled = true
                return Response.json({ available: true, source: "data_dir" })
            }
            if (url.endsWith("/system/runtime")) {
                return Response.json({
                    profile: "local",
                    version: "0.8.0",
                    desktop_mode: true,
                    search_mode: "fts",
                    features: {},
                    optional_capabilities: {
                        pdf_export: { available: true, provider: "edge" },
                        docx_export: { available: true },
                        ffmpeg: { available: ffmpegInstalled, source: ffmpegInstalled ? "data_dir" : "none", managed: ffmpegInstalled },
                        tts: { service: "openai/tts-1", mode: "cloud", ready: true, output_format: ffmpegInstalled ? "mp3" : "wav" },
                        local_ml: { available: false },
                    },
                })
            }
            return Response.json({})
        })
        vi.stubGlobal("fetch", fetchMock)

        render(<PodcastsPanel searchSpaceId={1} />)
        const btn = await screen.findByRole("button", { name: /下载 FFmpeg/ })
        expect(screen.getByText(/WAV/)).toBeInTheDocument()

        fireEvent.click(btn)
        await waitFor(() => {
            expect(fetchMock.mock.calls.some(([u, i]) => String(u).endsWith("/tools/ffmpeg/install") && i?.method === "POST")).toBe(true)
        })
        await waitFor(() => {
            expect(screen.queryByRole("button", { name: /下载 FFmpeg/ })).toBeNull()
        })
    })

    it("stays silent and non-blocking in Server mode or when runtime fetch fails", async () => {
        capabilities.profile = "server"
        capabilities.features = { settings_editable: false, maintenance_actions: false }
        vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("network down")))

        render(<PodcastsPanel searchSpaceId={1} />)
        await waitFor(() => expect(mockGetPodcasts).toHaveBeenCalled())
        expect(screen.queryByText(/未配置云端语音合成/)).toBeNull()
        expect(screen.queryByRole("button", { name: /下载 FFmpeg/ })).toBeNull()
    })

    it("displays gentle browser hint beside PDF format in BookExportPanel when pdf_export.available is false", async () => {
        vi.stubGlobal(
            "fetch",
            vi.fn(async (url: string) => {
                if (url.endsWith("/system/runtime")) {
                    return Response.json({
                        profile: "local",
                        version: "0.8.0",
                        desktop_mode: true,
                        search_mode: "fts",
                        features: {},
                        optional_capabilities: {
                            pdf_export: { available: false, provider: null },
                            docx_export: { available: true },
                            ffmpeg: { available: false, source: "none", managed: false },
                            tts: { service: null, mode: "unconfigured", ready: false, output_format: "wav" },
                            local_ml: { available: false },
                        },
                    })
                }
                return Response.json({})
            }),
        )

        render(
            <BookExportPanel
                bookId={1}
                exportEnabled
                exportFormats={["markdown_zip", "epub", "pdf", "docx"]}
            />,
        )
        expect(await screen.findByText(/未检测到系统 Edge\/Chrome/)).toBeInTheDocument()
    })
})
